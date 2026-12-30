using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using Avalonia.Automation;
using Avalonia.Controls;
using Avalonia.Media;
using Avalonia.Platform.Storage;
using MFAAvalonia.Helper;
using Newtonsoft.Json;
using Newtonsoft.Json.Linq;

namespace MFAAvalonia.Pcr;

internal static class PcrClanTrialCalculator
{
    private const string Release = "https://github.com/cc004/PCRCalculator/releases/tag/v2.11.0";
    private const string License = "https://github.com/cc004/PCRCalculator/blob/c7ffab0db7106ed55a008ed63a9acd60bd8c392a/LICENSE";
    private const string Bootstrap = "import runpy,sys;sys.path.insert(0,sys.argv.pop(1));runpy.run_module('pcr_maa.clan_calculator',run_name='__main__')";
    private sealed record Settings(bool Enabled, string Executable);

    private static string SettingsPath(string directory) => Path.Combine(directory, "clan-trial-calculator.json");

    private static Settings ReadSettings(string directory)
    {
        var path = SettingsPath(directory);
        if (!File.Exists(path)) return new(false, "");
        var value = JObject.Parse(File.ReadAllText(path));
        if (value["version"]?.Type != JTokenType.Integer || (int)value["version"]! != 1 ||
            value["enabled"]?.Type != JTokenType.Boolean || value["executable"]?.Type != JTokenType.String)
            throw new InvalidDataException("计算器设置格式有误，请重新保存。");
        return new((bool)value["enabled"]!, (string)value["executable"]!);
    }

    internal static string ExecutableForReuse(string directory) => LocalExecutable(ReadSettings(directory).Executable);

    private static string LocalExecutable(string path)
    {
        if (!Path.IsPathFullyQualified(path) || path.StartsWith(@"\\", StringComparison.Ordinal) ||
            path.StartsWith("//", StringComparison.Ordinal) ||
            !string.Equals(Path.GetExtension(path), ".exe", StringComparison.OrdinalIgnoreCase) || !File.Exists(path))
            throw new InvalidDataException("请选择本机已解压的 PCRCalculatorServer.exe。");
        return Path.GetFullPath(path);
    }

    internal static Control CreateSettingsView(string repository, string configDirectory, Action? settingsChanged = null)
    {
        var panel = new StackPanel { Spacing = 6 };
        var enabled = new CheckBox { Content = PcrText.T("pcr.clan.trial.calculator.create_settings_view") };
        var path = new TextBox { Watermark = PcrText.T("pcr.clan.trial.calculator.create_settings_view_2"), MinWidth = 200 };
        var status = new TextBlock { TextWrapping = TextWrapping.Wrap };
        var browse = new Button { Content = PcrText.T("pcr.clan.trial.calculator.create_settings_view_3") };
        var check = new Button { Content = PcrText.T("pcr.clan.trial.calculator.create_settings_view_4") };
        var save = new Button { Content = PcrText.T("pcr.clan.trial.calculator.create_settings_view_5") };
        foreach (var (control, name) in new (Control, string)[] { (enabled, PcrText.T("pcr.clan.trial.calculator.create_settings_view")),
            (path, PcrText.T("pcr.clan.trial.calculator.create_settings_view_7")), (browse, PcrText.T("pcr.clan.trial.calculator.create_settings_view_8")), (check, PcrText.T("pcr.clan.trial.calculator.create_settings_view_6")),
            (save, PcrText.T("pcr.clan.trial.calculator.create_settings_view_5")), (status, PcrText.T("pcr.clan.trial.calculator.create_settings_view_9")) })
            AutomationProperties.SetName(control, name);
        try
        {
            var settings = ReadSettings(configDirectory);
            enabled.IsChecked = settings.Enabled;
            path.Text = settings.Executable;
        }
        catch (Exception ex) { status.Text = ex.Message; }

        browse.Click += async (_, _) =>
        {
            try
            {
                var storage = TopLevel.GetTopLevel(panel)?.StorageProvider
                    ?? throw new IOException("文件选择器不可用，请直接输入本机路径。");
                var selection = await storage.OpenFilePickerAsync(new FilePickerOpenOptions {
                    Title = PcrText.T("pcr.clan.trial.calculator.create_settings_view_10"), AllowMultiple = false,
                    FileTypeFilter = [new FilePickerFileType(PcrText.T("pcr.clan.trial.calculator.create_settings_view_11")) { Patterns = ["*.exe"] }]
                });
                if (selection.Count != 0)
                    path.Text = LocalExecutable(selection[0].TryGetLocalPath() ?? "");
            }
            catch (Exception ex) { status.Text = ex.Message; }
        };
        CancellationTokenSource? checking = null;
        panel.DetachedFromVisualTree += (_, _) => checking?.Cancel();
        check.Click += async (_, _) =>
        {
            if (checking != null) return;
            using var cancellation = new CancellationTokenSource();
            checking = cancellation;
            check.IsEnabled = false;
            try
            {
                var selected = path.Text?.Trim() ?? "";
                var request = Envelope(repository, LocalExecutable(selected));
                request["check_install"] = true;
                status.Text = PcrText.T("pcr.clan.trial.calculator.create_settings_view_12");
                var reply = await Task.Run(() => Call(repository, request, cancellation.Token), cancellation.Token);
                cancellation.Token.ThrowIfCancellationRequested();
                status.Text = selected == path.Text?.Trim() ? (string?)reply["reason"] ?? PcrText.T("pcr.clan.trial.calculator.create_settings_view_13")
                    : PcrText.T("pcr.clan.trial.calculator.create_settings_view_14");
            }
            catch (OperationCanceledException) { status.Text = PcrText.T("pcr.clan.trial.calculator.create_settings_view_15"); }
            catch (Exception ex) { status.Text = ex.Message; }
            finally { checking = null; check.IsEnabled = true; }
        };
        save.Click += (_, _) =>
        {
            try
            {
                var executable = path.Text?.Trim() ?? "";
                var on = enabled.IsChecked == true;
                if (on) executable = LocalExecutable(executable);
                Directory.CreateDirectory(configDirectory);
                JsonHelper.SaveJsonTextAtomicallyOrThrow(SettingsPath(configDirectory), new JObject {
                    ["version"] = 1, ["enabled"] = on, ["executable"] = executable
                }.ToString(Formatting.Indented));
                settingsChanged?.Invoke();
                status.Text = on ? PcrText.T("pcr.clan.trial.calculator.create_settings_view_16") : PcrText.T("pcr.clan.trial.calculator.create_settings_view_17");
            }
            catch (Exception ex) { status.Text = ex.Message; }
        };
        var buttons = new WrapPanel();
        foreach (var button in new[] { browse, check, save }) buttons.Children.Add(button);
        var links = new WrapPanel();
        foreach (var (label, target) in new[] { (PcrText.T("pcr.clan.trial.calculator.create_settings_view_18"), Release), (PcrText.T("pcr.clan.trial.calculator.create_settings_view_19"), License),
                     (PcrText.T("pcr.clan.trial.calculator.create_settings_view_20"), Path.Combine(repository, "src", "pcr_maa")) })
        {
            var link = new Button { Content = label };
            link.Click += (_, _) =>
            {
                try { PcrFeedbackActions.Open(target); }
                catch (Exception ex) { status.Text = ex.Message; }
            };
            links.Children.Add(link);
        }
        panel.Children.Add(enabled);
        panel.Children.Add(new TextBlock { Text = PcrText.T("pcr.clan.trial.calculator.create_settings_view_21"), TextWrapping = TextWrapping.Wrap });
        panel.Children.Add(path); panel.Children.Add(buttons); panel.Children.Add(links); panel.Children.Add(status);
        return panel;
    }

    private static JObject Envelope(string repository, string executable) => new() {
        ["executable"] = executable, ["product_root"] = Path.GetFullPath(repository),
        ["cache_dir"] = Path.Combine(Path.GetFullPath(repository), ".runtime", "clan-calculator-cache")
    };

    private static JObject Numbers(JToken? source, params string[] fields)
    {
        var result = new JObject();
        foreach (var name in fields)
            if (source is JObject obj && obj[name] is { Type: JTokenType.Integer or JTokenType.Boolean } value)
                result[name] = value.DeepClone();
        return result;
    }

    private static void Rows(JObject dest, JObject source, string field, params string[] allowed)
    {
        if (source[field] is JArray array)
            dest[field] = new JArray(array.OfType<JObject>().Select(row => Numbers(row, allowed)));
    }

    private static JArray RoleRows(JArray roles) =>
        new(roles.OfType<JObject>().Select(role => {
            var fields = Numbers(role, "role_id");
            Rows(fields, role, "slots", "slot","slot_level","enhance_level");
            return fields;
        }));

    internal static JObject BuildRequest(string repository, string configDirectory, string executable,
        JObject snapshot, IReadOnlyDictionary<string,JObject> jobs)
    {
        var projectedJobs = new JObject();
        var wanted = new HashSet<int>();
        foreach (var (key, job) in jobs)
        {
            var copy = Numbers(job, "boss", "round_min", "round_max", "auto");
            foreach (var name in new[] { "server", "content_version", "period", "phase", "boss_name", "support_mode" })
                if (job[name]?.Type == JTokenType.String) copy[name] = job[name]!.DeepClone();
            foreach (var name in new[] { "unit_ids", "stars" })
                if (job[name] is JArray numbers && numbers.All(n => n.Type is JTokenType.Integer or JTokenType.Null))
                    copy[name] = numbers.DeepClone();
            if (copy["unit_ids"] is JArray ids)
            {
                var settings = new JObject();
                foreach (var id in ids.Where(id => id.Type == JTokenType.Integer))
                {
                    wanted.Add((int)id);
                    if (job["set_by_unit"] is JObject set && set[id.ToString()]?.Type == JTokenType.Boolean)
                        settings[id.ToString()] = set[id.ToString()]!.DeepClone();
                }
                copy["set_by_unit"] = settings;
            }
            // The adapter only needs to distinguish no-timeline jobs. A timeline's contents stay in the guide.
            if (job["switches"] is JArray timeline)
                copy["switches"] = timeline.Count == 0 ? new JArray() : new JArray(true);
            projectedJobs[key] = copy;
        }
        var data = new JObject();
        foreach (var name in new[] { "server", "content_version" })
            if (snapshot[name]?.Type == JTokenType.String) data[name] = snapshot[name]!.DeepClone();
        var units = new JArray();
        foreach (var unit in (snapshot["units"] as JArray ?? []).OfType<JObject>())
        {
            if (unit["unit_id"]?.Type != JTokenType.Integer || !wanted.Contains((int)unit["unit_id"]!)) continue;
            var copy = Numbers(unit, "unit_id", "level", "rank", "rarity", "battle_rarity", "equipment_count");
            if (unit["equip_levels"] is JArray { Count: 6 } levels &&
                levels.All(n => n.Type is JTokenType.Null or JTokenType.Integer))
                copy["equip_levels"] = levels.DeepClone();
            copy["skills"] = Numbers(unit["skills"], "ub", "s1", "s2", "ex");
            Rows(copy, unit, "unique_equipment", "slot", "is_equipped", "level");
            Rows(copy, unit, "clan_ex_equipment", "slot", "is_equipped", "equipment_id", "enhancement_pt", "rank");
            units.Add(copy);
        }
        data["units"] = units;
        if (snapshot["account"] is JObject account)
        {
            var copy = new JObject();
            if (account["attribute_skill"] is JObject skill) copy["attribute_skill"] = Numbers(skill, "page", "completed_merge");
            if (account["master_skill"] is JObject master) copy["master_skill"] = Numbers(master, "node");
            Rows(copy, account, "attribute_levels", "talent_id", "level");
            if (account["unit_roles"] is JArray roles) copy["unit_roles"] = RoleRows(roles);
            if (account["calculator_progress"] is JObject progress)
            {
                var training = new JObject();
                foreach (var key in new[] { "attribute_nodes", "attribute_points" })
                    if (progress[key] is JObject values && values.Properties().All(p =>
                        int.TryParse(p.Name, out var id) && id > 0 && p.Value.Type == JTokenType.Integer))
                        training[key] = values.DeepClone();
                if (progress["master_node"] is JObject node) training["master_node"] = Numbers(node, "id", "level");
                if (progress["role_slots"] is JArray slots) training["role_slots"] = RoleRows(slots);
                copy["calculator_progress"] = training;
            }
            data["account"] = copy;
        }
        var request = Envelope(repository, executable);
        request["snapshot"] = data; request["jobs"] = projectedJobs;
        return request;
    }

    internal static IReadOnlyDictionary<string,(long? Damage,string Reason)> Estimate(string repository,
        string configDirectory, JObject snapshot, IReadOnlyDictionary<string,JObject> jobs, CancellationToken cancellation = default)
    {
        IReadOnlyDictionary<string,(long?,string)> Missing(string reason) =>
            jobs.Keys.ToDictionary(key => key, _ => ((long?)null, reason), StringComparer.Ordinal);
        if (jobs.Count == 0) return Missing("");
        try
        {
            cancellation.ThrowIfCancellationRequested();
            var settings = ReadSettings(configDirectory);
            if (!settings.Enabled) return Missing(PcrText.T("pcr.clan.trial.calculator.pcr_clan_trial_calculator"));
            var request = BuildRequest(repository, configDirectory, LocalExecutable(settings.Executable), snapshot, jobs);
            var reply = Call(repository, request, cancellation);
            if (reply["results"] is not JObject scores) return Missing((string?)reply["reason"] ?? PcrText.T("pcr.clan.trial.calculator.pcr_clan_trial_calculator_2"));
            return jobs.Keys.ToDictionary(key => key, key =>
            {
                var score = scores[key] as JObject;
                long? damage = score?["damage"]?.Type == JTokenType.Integer ? (long?)score["damage"] : null;
                return (damage >= 0 ? damage : null, (string?)score?["reason"] ?? PcrText.T("pcr.clan.trial.calculator.pcr_clan_trial_calculator_3"));
            }, StringComparer.Ordinal);
        }
        catch (OperationCanceledException) when (cancellation.IsCancellationRequested) { throw; }
        catch (Exception ex) { return Missing(PcrText.T("pcr.clan.trial.calculator.pcr_clan_trial_calculator_4", ex.Message)); }
    }

    private static JObject Call(string root, JObject request, CancellationToken cancellation)
    {
        using var deadline = CancellationTokenSource.CreateLinkedTokenSource(cancellation);
        deadline.CancelAfter(TimeSpan.FromSeconds(435));
        using var child = new PcrWindowsChild();
        try
        {
            PcrRuntimePaths.RequireUpdateComplete(AppContext.BaseDirectory, root);
            child.Start(PcrRuntimePaths.ResolvePython(root), root, "-I", "-B", "-X", "utf8", "-u", "-c", Bootstrap, Path.Combine(root, "src"));
            child.Send(request.ToString(Formatting.None)).WaitAsync(deadline.Token).GetAwaiter().GetResult();
            child.CloseInput();
            Task.WhenAll(child.StdoutCompletion, child.StderrCompletion).WaitAsync(deadline.Token).GetAwaiter().GetResult();
            while (!child.Exited) { deadline.Token.ThrowIfCancellationRequested(); Thread.Sleep(20); }
            JObject? response = null;
            string? environmentError = null;
            while (child.Lines.Reader.TryRead(out var line))
            {
                if (!line.Error) response = JObject.Parse(line.Text);
                else if (line.Text.Contains("did not find executable", StringComparison.OrdinalIgnoreCase))
                    environmentError = "项目的 Python 环境指向失效路径，请使用随包运行环境或修复开发环境。";
                else if (line.Text.Contains("No module named", StringComparison.Ordinal) ||
                         line.Text.Contains("ModuleNotFoundError", StringComparison.Ordinal))
                    environmentError = "随包适配器或依赖缺失，请重新解压完整 Maa-PCR 程序包。";
            }
            if (child.ExitCode != 0 || response == null)
                throw new IOException(environmentError ?? "适配器未返回结果，请检查程序完整性和计算器版本。");
            return response;
        }
        catch (OperationCanceledException) when (!cancellation.IsCancellationRequested)
        { throw new TimeoutException("本地估算超时，请检查素材缓存后重新配队。"); }
    }
}
