using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using Avalonia;
using Avalonia.Automation;
using Avalonia.Controls;
using Avalonia.Input.Platform;
using Avalonia.Layout;
using Avalonia.Media;
using Avalonia.Media.Imaging;
using Avalonia.Platform.Storage;
using Avalonia.Threading;
using Newtonsoft.Json.Linq;

namespace MFAAvalonia.Pcr;

public sealed partial class PcrClanDailyPlanView
{
    private readonly ComboBox manualPhase = new() { ItemsSource = new[] { "B", "C", "D", "E" }, SelectedIndex = 2, MinWidth = 80 };
    private readonly TextBox manualRound = new() { Watermark = "周目可留空", MaxLength = 6, Width = 135 };
    private readonly CheckBox[] manualBosses = Enumerable.Range(1, 5).Select(i => new CheckBox
        { Content = $"BOSS {i}", IsChecked = true, Margin = new Thickness(0, 0, 10, 0) }).ToArray();
    private readonly TextBlock manualStatus = Note("");
    private readonly TextBlock manualFiles = Note("");
    private readonly StackPanel manualResult = new() { Spacing = 8 };
    private readonly HashSet<string> manualBundles = new(StringComparer.OrdinalIgnoreCase);
    private readonly List<Bitmap> manualImages = new();
    private readonly DispatcherTimer manualExpiry = new();
    private Control[] presetControls = Array.Empty<Control>();
    private Button manualFind = null!, manualClose = null!;
    private bool guideLoading, manualBusy;
    private CancellationTokenSource? evidenceCancellation;
    internal Task PendingManualProof { get; private set; } = Task.CompletedTask;
    internal event EventHandler? ManualModeChanged;
    internal bool ManualActive { get; private set; }

    private Control CreateManualSearch()
    {
        var panel = new StackPanel { Spacing = 6 };
        var actions = new WrapPanel();
        manualFind = Button("帮我配三刀", () => _ = PreviewManualAsync());
        manualFind.Classes.Add("Flat");
        manualFind.Classes.Add("Rounded");
        manualClose = Button("返回三刀预设", CloseManual);
        manualClose.IsVisible = false;
        actions.Children.Add(manualFind);
        actions.Children.Add(new TextBlock { Text = "阶段", VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(4, 0, 6, 0) });
        AutomationProperties.SetName(manualPhase, "手动配刀阶段");
        AutomationProperties.SetName(manualRound, "手动配刀周目");
        manualPhase.Margin = manualRound.Margin = new Thickness(0, 0, 8, 3);
        actions.Children.Add(manualPhase);
        actions.Children.Add(manualRound);
        actions.Children.Add(Button("添加作业包", PickManualBundles));
        actions.Children.Add(manualClose);
        panel.Children.Add(actions);
        var bosses = new WrapPanel();
        foreach (var boss in manualBosses)
        {
            bosses.Children.Add(boss);
            boss.IsCheckedChanged += (_, _) => ManualFiltersChanged();
        }
        panel.Children.Add(bosses);
        panel.Children.Add(Note("检索本期作业包和已保存的作业，三队不借人、不重人。无需先试刀，确认后自己在游戏里出刀。"));
        panel.Children.Add(manualFiles);
        manualFiles.IsVisible = false;
        manualPhase.SelectionChanged += (_, _) => ManualFiltersChanged();
        manualRound.PropertyChanged += (_, change) => { if (change.Property == TextBox.TextProperty) ManualFiltersChanged(); };
        AutomationProperties.SetName(manualStatus, "手动配刀结果");
        manualStatus.IsVisible = false;
        panel.Children.Add(manualStatus);
        panel.Children.Add(manualResult);
        manualExpiry.Tick += (_, _) =>
        {
            ClearManualResult();
            manualStatus.Text = "账号资料过期或已换期，请重新核对账号和作业后配队。";
        };
        DetachedFromVisualTree += (_, _) => { if (ManualActive) CancelPendingLoad(); };
        return panel;
    }

    private async void PickManualBundles()
    {
        try
        {
            if (TopLevel.GetTopLevel(this) is not { } owner) return;
            var files = await owner.StorageProvider.OpenFilePickerAsync(new FilePickerOpenOptions
            {
                Title = "添加本期作业包，可多选", AllowMultiple = true,
                FileTypeFilter = new[] { new FilePickerFileType("作业包 JSON") { Patterns = new[] { "*.json" } } }
            });
            if (files.Count == 0) return;
            var paths = files.Select(f => f.TryGetLocalPath() ?? throw new InvalidDataException("只能选择本机作业包。")).ToArray();
            manualBundles.UnionWith(paths);
            if (manualBusy) CancelPendingLoad();
            manualFiles.IsVisible = true;
            manualFiles.Text = $"本次另选 {manualBundles.Count} 个作业包。返回预设时移除这些临时选择。";
            await PreviewManualAsync();
        }
        catch (Exception ex)
        {
            SetManualActive(true);
            CancelPendingLoad();
            manualStatus.Text = "添加失败，" + ex.Message;
        }
    }

    private void ManualFiltersChanged()
    {
        if (!ManualActive) return;
        CancelPendingLoad();
        manualStatus.Text = "筛选条件已改变，请重新点击“帮我配三刀”。";
    }

    internal void SetGuideLoading(bool loading)
    {
        guideLoading = loading;
        manualFind.IsEnabled = !loading && !manualBusy;
    }

    internal void ShowManualInputError(string error)
    {
        if (ManualActive) manualStatus.Text = "资料未载入，" + error;
    }

    private void SetManualActive(bool active)
    {
        if (ManualActive == active) return;
        ManualActive = active;
        foreach (var control in presetControls) control.IsVisible = !active;
        manualStatus.IsVisible = manualClose.IsVisible = active;
        ManualModeChanged?.Invoke(this, EventArgs.Empty);
    }

    internal void CloseManual()
    {
        if (!ManualActive) return;
        CancelPendingLoad();
        manualBundles.Clear();
        manualFiles.IsVisible = false;
        SetManualActive(false);
    }

    private void ClearManualResult()
    {
        evidenceCancellation?.Cancel();
        evidenceCancellation = null;
        manualExpiry.Stop();
        manualResult.Children.Clear();
        foreach (var image in manualImages) image.Dispose();
        manualImages.Clear();
        manualBusy = false;
        manualFind.IsEnabled = !guideLoading;
        if (ManualActive) manualStatus.Text = "资料或作业已改变，请重新点击“帮我配三刀”。";
    }

    internal Task PreviewManualAsync() => ReadManualAsync(null);

    private Task ReadManualAsync(PcrClanManualMatch? previous, Dictionary<string, string>? previousProofs = null)
    {
        if (manualBusy || guideLoading) return pendingLoad;
        var version = BeginOperation();
        SetManualActive(true);
        var text = manualRound.Text?.Trim();
        var query = new PcrClanManualQuery((string?)manualPhase.SelectedItem ?? "",
            string.IsNullOrEmpty(text) ? null : int.TryParse(text, NumberStyles.None, CultureInfo.InvariantCulture, out var round) ? round : 0,
            manualBosses.Select((boss, i) => boss.IsChecked == true ? 1 << i : 0).Sum());
        var extra = manualBundles.ToArray();
        var current = recommendationContext();
        var cancellation = previewCancellation = new CancellationTokenSource();
        manualFind.IsEnabled = false;
        manualBusy = true;
        manualStatus.Text = previous == null ? "正在用本号角色检索作业…" : "正在复核账号、作业和原图…";
        return pendingLoad = Complete();

        async Task Complete()
        {
            var images = new Dictionary<string, Bitmap>(StringComparer.OrdinalIgnoreCase);
            var portraits = new Dictionary<int, Bitmap>();
            await loadGate.WaitAsync().ConfigureAwait(false);
            try
            {
                var token = cancellation.Token;
                var match = await Task.Run(() =>
                {
                    token.ThrowIfCancellationRequested();
                    var result = PcrClanDailyPlan.MatchManual(current, extra, query, guideStatePath, configDirectory,
                        repository, DateTimeOffset.Now, token);
                    if (previous != null && result.Fingerprint != previous.Fingerprint)
                        throw new InvalidDataException("资料、作业或装备要求已改变，请重新配队。");
                    foreach (var row in result.Teams)
                    {
                        token.ThrowIfCancellationRequested();
                        if (images.ContainsKey(row.ImagePath)) continue;
                        var bytes = PcrGuideData.ReadLocal(row.ImagePath);
                        if (PcrClanGuide.Hash(bytes) != row.ImageSha256) throw new IOException("原图已改变，请重新导入作业。");
                        using var buffer = new MemoryStream(bytes);
                        images.Add(row.ImagePath, new Bitmap(buffer));
                    }
                    LoadManualPortraits(repository, result, portraits, token);
                    return result;
                }, token).ConfigureAwait(false);
                await Dispatcher.UIThread.InvokeAsync(() =>
                {
                    if (version != loadVersion || !ManualActive) return;
                    var selected = recommendationContext();
                    if (current.SnapshotSha256 != selected.SnapshotSha256 || current.SnapshotPath != selected.SnapshotPath
                        || current.BundlePath != selected.BundlePath || current.BundleSha256 != selected.BundleSha256)
                        throw new InvalidDataException("账号或作业已改变，请重新配队。");
                    ShowManual(match, images, portraits, previousProofs, current);
                    manualImages.AddRange(images.Values);
                    manualImages.AddRange(portraits.Values);
                    images.Clear();
                    portraits.Clear();
                });
            }
            catch (Exception ex)
            {
                await Dispatcher.UIThread.InvokeAsync(() =>
                {
                    if (version != loadVersion) return;
                    ClearManualResult();
                    manualStatus.Text = "未生成手动方案，" + ex.Message;
                });
            }
            finally
            {
                foreach (var image in images.Values) image.Dispose();
                foreach (var portrait in portraits.Values) portrait.Dispose();
                loadGate.Release();
                await Dispatcher.UIThread.InvokeAsync(() =>
                {
                    if (previewCancellation == cancellation) previewCancellation = null;
                    cancellation.Dispose();
                    if (version != loadVersion) return;
                    manualBusy = false;
                    manualFind.IsEnabled = !guideLoading;
                });
            }
        }
    }

    // Only use a local icon with the same form, catalog name and star variant.
    // An absent or incomplete character pack must not block a text-only lineup.
    internal static void LoadManualPortraits(string repository, PcrClanManualMatch result,
        Dictionary<int, Bitmap> portraits, CancellationToken token)
    {
        try
        {
            var pack = Path.Combine(repository, "assets", "character-pack");
            var characters = PcrClanGuide.ReadJson(Path.Combine(pack, "characters.json"));
            var icons = PcrClanGuide.ReadJson(Path.Combine(pack, "icons.json"));
            if (characters["characters"] is not JArray catalog || icons["characterIcons"] is not JArray rows) return;
            var names = catalog.OfType<JObject>().ToDictionary(row => (string)row["id"]!, StringComparer.Ordinal);
            var members = result.Teams.SelectMany(team => team.Roster)
                .Where(member => member.UnitId % 100 == 1)
                .ToDictionary(member => (member.UnitId / 100).ToString(CultureInfo.InvariantCulture));
            var picks = rows.OfType<JObject>().Where(row =>
            {
                var key = (string?)row["ownerId"] ?? "";
                if (!members.TryGetValue(key, out var member) || !names.TryGetValue(key, out var character)
                    || (string?)character["officialName"] != member.Name && (string?)character["name"] != member.Name) return false;
                var variant = member.Stars == 6 ? "61" : member.Stars >= 3 ? "31" : "11";
                return (string?)row["variant"] == variant && (string?)row["format"] == "png"
                    && (string?)row["file"] == $"icons/characters/icon_unit_{key}{variant}.png";
            }).ToArray();
            var index = PcrLabyrinthCharacterCatalog.ReadIconIndex(new JObject { ["characterIcons"] = new JArray(picks) });
            foreach (var row in picks)
            {
                token.ThrowIfCancellationRequested();
                var key = (string)row["ownerId"]!;
                var id = members[key].UnitId;
                if (portraits.ContainsKey(id) || PcrLabyrinthCharacter.IconPathFor(pack, index, key) is not { } path) continue;
                try
                {
                    var bytes = PcrGuideData.ReadLocal(path);
                    if (PcrClanGuide.Hash(bytes) != (string?)row["sha256"]) continue;
                    using var stream = new MemoryStream(bytes);
                    portraits.Add(id, Bitmap.DecodeToWidth(stream, 72));
                }
                catch (Exception error) when (error is not OperationCanceledException) { /* Optional icon. */ }
            }
        }
        catch (Exception error) when (error is not OperationCanceledException) { /* Local pack unavailable. */ }
    }

    private static Control ManualLineup(PcrClanManualTeam team, IReadOnlyDictionary<int, Bitmap> portraits)
    {
        var lineup = new WrapPanel { ItemWidth = 170 };
        foreach (var member in team.Roster)
        {
            var cell = new Grid { ColumnDefinitions = new ColumnDefinitions("Auto,*"), Margin = new Thickness(0, 2, 6, 4) };
            if (portraits.TryGetValue(member.UnitId, out var portrait))
                cell.Children.Add(new Image { Source = portrait, Width = 36, Height = 36, Margin = new Thickness(0, 0, 6, 0) });
            var text = new StackPanel();
            text.Children.Add(Note(member.Name));
            text.Children.Add(Note(member.Settings));
            Grid.SetColumn(text, 1);
            cell.Children.Add(text);
            AutomationProperties.SetName(cell, member.Name + " " + member.Settings);
            lineup.Children.Add(cell);
        }
        return lineup;
    }

    private async Task CopyManualAsync(string summary, TextBlock feedback)
    {
        try
        {
            var clipboard = TopLevel.GetTopLevel(this)?.Clipboard ?? throw new InvalidOperationException();
            await clipboard.SetTextAsync(summary);
            feedback.Text = "三刀已复制，包含星级、SET、AUTO 和操作时点。";
        }
        catch (Exception)
        {
            feedback.Text = "无法访问剪贴板，请展开下方文字手动复制。";
        }
    }

    private void ShowManual(PcrClanManualMatch result, IReadOnlyDictionary<string, Bitmap> images,
        IReadOnlyDictionary<int, Bitmap> portraits, Dictionary<string, string>? previousProofs, PcrClanGuideDocument current)
    {
        var confirmed = previousProofs != null;
        var proofs = previousProofs ?? new Dictionary<string, string>();
        var waiting = new Dictionary<string, (TextBlock Title, string Prefix)>();
        var now = DateTimeOffset.Now;
        var cst = now.ToOffset(TimeSpan.FromHours(8));
        var nextPeriod = new DateTimeOffset(cst.AddHours(-5).Year, cst.AddHours(-5).Month, 1, 5, 0, 0, cst.Offset).AddMonths(1);
        var validUntil = result.ExpiresAt < nextPeriod ? result.ExpiresAt : nextPeriod;
        if (validUntil <= now || result.Period != PcrClanManualQuery.PeriodAt(now))
            throw new InvalidDataException("账号资料过期或已换期。请重新配队。");
        manualExpiry.Interval = validUntil - now;
        manualExpiry.Start();
        manualStatus.Text = $"{result.Period} · 账号 {result.Account} · " + (confirmed
            ? $"已确认手动方案 · {result.Rounds}。请在游戏中核对当前 BOSS、剩余次数和今天已用角色，自行出刀。" : result.Summary);
        var pending = new List<CheckBox>();
        var confirm = Button("确认三刀，我自己出刀", () =>
        {
            if (pending.All(check => check.IsChecked == true)) _ = ReadManualAsync(result, proofs);
        });
        for (var index = 0; index < result.Teams.Length; index++)
        {
            var team = result.Teams[index];
            var readProof = !confirmed && !team.NeedsReview && !string.IsNullOrEmpty(team.Source.ConfirmedFor);
            var statusLabel = team.NeedsReview ? (confirmed ? "玩家已核对 · 建议模拟" : "待核对作业")
                : readProof ? "建议模拟 · 正在核对本号记录" : proofs.GetValueOrDefault(team.Key, "建议模拟 · 暂无已核实的同条件记录");
            var prefix = $"第 {index + 1} 刀    {team.Label}    ·    ";
            var title = Note(prefix + statusLabel);
            if (readProof) waiting[team.Key] = (title, prefix);
            title.FontWeight = FontWeight.SemiBold;
            title.FontSize = 15;
            var group = new StackPanel { Spacing = 4, Margin = new Thickness(0, 4, 0, 4) };
            group.Children.Add(title);
            group.Children.Add(ManualLineup(team, portraits));
            group.Children.Add(Note(team.Operations));
            var damage = team.Damage is long value ? $"作者参考 {value:N0}" : "作者未提供参考伤害";
            var original = new Expander { Header = $"原图 · {team.Origin} · {damage}", IsExpanded = team.NeedsReview && !confirmed,
                Content = new Image { Source = images[team.ImagePath], Stretch = Stretch.Uniform, StretchDirection = StretchDirection.DownOnly, MaxHeight = 680 } };
            group.Children.Add(original);
            if (team.NeedsReview && !confirmed)
            {
                group.Children.Add(Note(string.Join("，", team.Review) + "。如有出入，请先到作业库修正。"));
                var check = new CheckBox { Content = $"我已对照原图核实第 {index + 1} 刀的五人、支援和操作" };
                check.IsCheckedChanged += (_, _) => confirm.IsEnabled = pending.All(c => c.IsChecked == true);
                pending.Add(check);
                group.Children.Add(check);
            }
            manualResult.Children.Add(group);
        }
        if (result.Teams.Length > 0)
        {
            manualResult.Children.Add(Note("建议先在游戏的团队战选择对应 BOSS，进入模拟战，按上面的星级和开场设置试刀。实测达标按作者参考伤害的 70% 或本号最低线判定，未登记的练度、EX 装备和专武请对照原图核实。"));
            if (result.Teams.Length == 3)
            {
                var actions = new WrapPanel();
                if (!confirmed)
                {
                    confirm.IsEnabled = pending.Count == 0;
                    actions.Children.Add(confirm);
                }
                var text = result.TeamText(confirmed);
                var feedback = Note("");
                feedback.VerticalAlignment = VerticalAlignment.Center;
                actions.Children.Add(Button("复制三刀摘要", () => _ = CopyManualAsync(text, feedback)));
                actions.Children.Add(feedback);
                manualResult.Children.Add(actions);
                manualResult.Children.Add(new Expander { Header = "三刀文字摘要",
                    Content = new SelectableTextBlock { Text = text, TextWrapping = TextWrapping.Wrap } });
            }
        }
        if (!string.IsNullOrWhiteSpace(result.Exclusions))
            manualResult.Children.Add(new Expander { Header = "未采用的作业与缺口", IsExpanded = result.Teams.Length < 3, Content = Note(result.Exclusions) });
        if (waiting.Count > 0)
            PendingManualProof = RefreshManualProofAsync(current, result, proofs, waiting);
    }

    // The optional local receipt reader must never hold up matching or manual confirmation.
    // Only the labels from this preview can be updated. A change cancels its reader.
    private async Task RefreshManualProofAsync(PcrClanGuideDocument current, PcrClanManualMatch result,
        Dictionary<string, string> proofs, Dictionary<string, (TextBlock Title, string Prefix)> waiting)
    {
        var source = evidenceCancellation = new CancellationTokenSource();
        var token = source.Token;
        var references = result.Teams.Where(team => waiting.ContainsKey(team.Key)).Select(team => team.Source).ToArray();
        var context = new PcrClanGuideDocument { SnapshotPath = current.SnapshotPath, SnapshotSha256 = current.SnapshotSha256 };
        context.Job["period"] = result.Period;
        try
        {
            var records = await Task.Run(() => PcrClanDailyPlan.ManualProofStatus(references, context, guideStatePath,
                configDirectory, repository, DateTimeOffset.Now, ProofReader ?? ((root, plans, speed) =>
                    PcrClanTrialProof.Read(root, plans, speed, token)), token), token).ConfigureAwait(false);
            await Dispatcher.UIThread.InvokeAsync(() =>
            {
                if (source != evidenceCancellation || !ManualActive) return;
                var selected = recommendationContext();
                if (current.SnapshotSha256 != selected.SnapshotSha256 || current.SnapshotPath != selected.SnapshotPath ||
                    current.BundlePath != selected.BundlePath || current.BundleSha256 != selected.BundleSha256) return;
                foreach (var (key, label) in waiting)
                {
                    proofs[key] = records.GetValueOrDefault(key, "建议模拟 · 暂无本号同条件记录");
                    label.Title.Text = label.Prefix + proofs[key];
                }
            });
        }
        catch (OperationCanceledException) when (token.IsCancellationRequested) { }
        finally
        {
            await Dispatcher.UIThread.InvokeAsync(() =>
            {
                if (source == evidenceCancellation) evidenceCancellation = null;
                source.Dispose();
            });
        }
    }
}
