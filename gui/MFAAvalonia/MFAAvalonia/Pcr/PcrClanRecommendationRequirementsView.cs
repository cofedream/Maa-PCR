using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Threading.Tasks;
using Avalonia;
using Avalonia.Automation;
using Avalonia.Controls;
using Avalonia.Layout;
using Avalonia.Media;
using Avalonia.Threading;
using Newtonsoft.Json.Linq;

namespace MFAAvalonia.Pcr;

public sealed class PcrClanRecommendationRequirementsView : UserControl
{
    private readonly string repository, configDirectory, guideStatePath;
    private readonly Func<PcrClanGuideDocument> current;
    private readonly Action invalidateRecommendation;
    private readonly TextBlock source = Note(""), damage = Note(""), readback = Note(""), status = Note("");
    private readonly TextBox minimum = new() { Watermark = PcrText.T("填写整数伤害"), MaxLength = 19, Width = 170, HorizontalAlignment = HorizontalAlignment.Left };
    private readonly Button reload = new() { Content = PcrText.T("读取当前作业条件") }, save = new() { Content = PcrText.T("保存本队条件") };
    private readonly StackPanel form = new() { Spacing = 6, IsVisible = false };
    private readonly Grid members = new() { ColumnDefinitions = new ColumnDefinitions("Auto,*,*"), ColumnSpacing = 12, RowSpacing = 4 };
    private readonly List<(int Id, int Slot, CheckBox Required, TextBox Level)> fields = new();
    private sealed record Selection(string Bundle, string Job, string Snapshot, string SnapshotPath, string Period)
    {
        internal static Selection From(PcrClanGuideDocument value) => new(value.BundleSha256, value.SelectedJobId, value.SnapshotSha256,
            value.SnapshotPath, (string?)value.Job["period"] ?? "");
    }
    private sealed record Entry(Selection Selection, PcrClanDailyPlanSlot Reference, JObject Job, JObject Snapshot,
        IReadOnlyDictionary<int, string> Names, PcrClanRecommendationNote Note, string? Stamp);
    private Entry? loaded;
    public Task PendingOperation { get; private set; } = Task.CompletedTask;

    public PcrClanRecommendationRequirementsView(string repository, string configDirectory, string guideStatePath, Func<PcrClanGuideDocument> current,
        Action invalidateRecommendation)
    {
        this.repository = repository; this.configDirectory = configDirectory; this.guideStatePath = guideStatePath;
        this.current = current; this.invalidateRecommendation = invalidateRecommendation;
        var panel = new StackPanel { Spacing = 6 };
        reload.Click += (_, _) => _ = ReloadAsync();
        save.Click += (_, _) => _ = RunAsync(true);
        AutomationProperties.SetName(minimum, PcrText.T("本队最低实测伤害"));
        form.Children.Add(source); form.Children.Add(damage); form.Children.Add(minimum);
        form.Children.Add(Note(PcrText.T("按原作业勾选需要的专武。作者要求等级时填写最低等级，未注明的项目留空。")));
        form.Children.Add(members); form.Children.Add(readback); form.Children.Add(save);
        panel.Children.Add(reload); panel.Children.Add(form); panel.Children.Add(status); Content = panel;
    }

    private static TextBlock Note(string text) => new() { Text = text, TextWrapping = TextWrapping.Wrap };
    public Task ReloadAsync() => RunAsync(false);

    private Task RunAsync(bool saving)
    {
        if (!PendingOperation.IsCompleted) return PendingOperation;
        try
        {
            var context = current();
            var selection = Selection.From(context);
            var previous = loaded;
            if (saving && (previous == null || previous.Selection != selection))
            {
                Clear(PcrText.T("已切换作业或账号，请读取当前作业条件。"));
                return Task.CompletedTask;
            }
            var note = saving ? ReadInputs() : null;
            if (!saving) { form.IsVisible = false; loaded = null; }
            reload.IsEnabled = form.IsEnabled = false;
            status.Text = saving ? PcrText.T("正在核对并保存本队条件…") : PcrText.T("正在读取本队作业和账号资料…");
            return PendingOperation = CompleteAsync(context, selection, previous, note);
        }
        catch (Exception ex) { status.Text = ex.Message; return Task.CompletedTask; }
    }

    private async Task CompleteAsync(PcrClanGuideDocument context, Selection selection, Entry? previous, PcrClanRecommendationNote? note)
    {
        try
        {
            var (reference, job, snapshot, catalog) = await Task.Run(() => PcrClanDailyPlan.LoadRecommendationEntry(context, guideStatePath,
                configDirectory, repository, DateTimeOffset.Now)).ConfigureAwait(false);
            if (note != null)
            {
                if (previous!.Reference.MaterialSha256 != reference.MaterialSha256 || previous.Reference.ConfirmedFor != reference.ConfirmedFor
                    || !await Dispatcher.UIThread.InvokeAsync(() => Selection.From(current()) == selection))
                    throw new InvalidOperationException("作业或账号资料已变化，请重新读取。");
            }
            var entry = await Task.Run(() =>
            {
                string? saved = null;
                if (note != null) saved = PcrClanRecommendationRequirements.Save(configDirectory, snapshot, reference, job, note, previous!.Stamp);
                var stored = PcrClanRecommendationRequirements.Read(configDirectory, snapshot, reference, job, out var stamp);
                if (saved != null && stamp != saved) throw new IOException("保存后条件又有变化，请重新读取。");
                return new Entry(selection, reference, job, snapshot, catalog.Units.ToDictionary(u => u.UnitId, u => u.Name), stored, stamp);
            }).ConfigureAwait(false);
            await Dispatcher.UIThread.InvokeAsync(() =>
            {
                if (note != null) invalidateRecommendation();
                if (Selection.From(current()) != selection) { Clear(PcrText.T("已切换作业或账号，请读取当前作业条件。")); return; }
                Show(entry);
                status.Text = note == null ? "" : PcrText.T("本队条件已保存并读回。");
            });
        }
        catch (Exception ex)
        {
            await Dispatcher.UIThread.InvokeAsync(() => { status.Text = ex.Message; });
        }
        finally { await Dispatcher.UIThread.InvokeAsync(() => { reload.IsEnabled = form.IsEnabled = true; }); }
    }

    private void Clear(string message)
    {
        loaded = null; form.IsVisible = false; status.Text = message;
    }

    private void Show(Entry entry)
    {
        loaded = entry; form.IsVisible = true;
        source.Text = PcrText.T("{0} · {1}{2} · {3} / {4} · 账号 {5}",
            entry.Job["period"], entry.Job["phase"], entry.Job["boss"], entry.Job["package"], entry.Job["team_label"], entry.Snapshot["account_id"]);
        var reference = (long?)entry.Job["reference_damage"];
        minimum.IsVisible = !reference.HasValue;
        minimum.Text = minimum.IsVisible ? entry.Note.MinimumDamage?.ToString(CultureInfo.InvariantCulture) : "";
        damage.Text = reference.HasValue
            ? PcrText.T("作者参考伤害 {0}，本号实测至少需 {1}（70%）。", reference.Value.ToString("N0"), Math.Ceiling(reference.Value * 0.7m).ToString("N0"))
            : PcrText.T("本队没有作者参考伤害。可以填写个人最低实测伤害作为达标线。");
        members.Children.Clear(); members.RowDefinitions.Clear(); fields.Clear();
        foreach (var id in entry.Job["unit_ids"]!.Values<int>())
        {
            var row = members.RowDefinitions.Count; members.RowDefinitions.Add(new RowDefinition(GridLength.Auto));
            var name = entry.Names.GetValueOrDefault(id) ?? id.ToString(CultureInfo.InvariantCulture);
            var label = Note(name); label.VerticalAlignment = VerticalAlignment.Center; Grid.SetRow(label, row); members.Children.Add(label);
            for (var slot = 1; slot <= 2; slot++)
            {
                var requirement = entry.Note.Equipment.SingleOrDefault(r => r.UnitId == id && r.Slot == slot);
                var check = new CheckBox { Content = PcrText.T("专武{0}", slot), IsChecked = requirement != null };
                var level = new TextBox { Width = 86, Watermark = PcrText.T("等级不限"), MaxLength = 9, IsEnabled = requirement != null,
                    Text = requirement?.MinimumLevel?.ToString(CultureInfo.InvariantCulture) };
                AutomationProperties.SetName(check, PcrText.T("{0}要求专武{1}", name, slot));
                AutomationProperties.SetName(level, PcrText.T("{0}专武{1}最低等级", name, slot));
                ToolTip.SetTip(check, PcrClanRecommendationRequirements.DescribeEquipment(entry.Snapshot, id, slot, entry.Names));
                fields.Add((id, slot, check, level));
                check.IsCheckedChanged += (_, _) => { level.IsEnabled = check.IsChecked == true; ShowReadback(); };
                level.TextChanged += (_, _) => ShowReadback();
                var pair = new WrapPanel(); pair.Children.Add(check); pair.Children.Add(level);
                Grid.SetRow(pair, row); Grid.SetColumn(pair, slot); members.Children.Add(pair);
            }
        }
        ShowReadback();
    }

    private PcrClanRecommendationNote ReadInputs()
    {
        long? threshold = null;
        if (minimum.IsVisible && !string.IsNullOrWhiteSpace(minimum.Text))
        {
            if (!long.TryParse(minimum.Text.Trim(), NumberStyles.None, CultureInfo.InvariantCulture, out var value) || value <= 0)
                throw new InvalidDataException("个人最低实测伤害需填写正整数。");
            threshold = value;
        }
        var equipment = new List<PcrClanGearRequirement>();
        foreach (var (id, slot, check, level) in fields.Where(field => field.Required.IsChecked == true))
        {
            int? requiredLevel = null;
            if (!string.IsNullOrWhiteSpace(level.Text))
            {
                if (!int.TryParse(level.Text.Trim(), NumberStyles.None, CultureInfo.InvariantCulture, out var value) || value is < 0 or > 100_000)
                    throw new InvalidDataException($"{AutomationProperties.GetName(level)}需填写 0 到 100000 的整数，等级不限时留空。");
                requiredLevel = value;
            }
            equipment.Add(new(id, slot, requiredLevel));
        }
        return new(threshold, equipment);
    }

    private void ShowReadback()
    {
        if (loaded == null) return;
        try
        {
            var note = ReadInputs();
            if (note.Equipment.Count == 0) { readback.Text = PcrText.T("当前作业尚未标明关键专武，待核对原作业。"); return; }
            var check = PcrClanRecommendationRequirements.Check(loaded.Snapshot, loaded.Job, note, loaded.Names);
            readback.Text = string.Join(Environment.NewLine, check.Missing.Select(text => PcrText.T("未满足 · {0}", text))
                .Concat(check.Unknown.Select(text => PcrText.T("待核对 · {0}", text))).Concat(check.Matched.Select(text => PcrText.T("已满足 · {0}", text))));
        }
        catch (Exception ex) { readback.Text = ex.Message; }
    }
}
