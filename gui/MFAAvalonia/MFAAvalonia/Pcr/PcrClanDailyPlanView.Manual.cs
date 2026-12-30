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
    private readonly ComboBox manualPhase = new() { ItemsSource = new[] { "B", "C", "D", "E" }, SelectedIndex = 2, MinWidth = 80, MaxDropDownHeight = 260 };
    private static readonly string ManualSearchHint = PcrText.T("pcr.clan.daily.plan.view.manual.pcr_clan_daily_plan_view");
    private readonly TextBlock manualHint = Note(ManualSearchHint);
    private readonly TextBox manualRound = new() { Watermark = PcrText.T("pcr.clan.daily.plan.view.manual.pcr_clan_daily_plan_view_2"), MaxLength = 6, Width = 135 };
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
    private bool guideLoading, manualBusy, planningPageOpen, phasePending;
    private CancellationTokenSource? evidenceCancellation;
    internal Task PendingManualProof { get; private set; } = Task.CompletedTask;
    // Only an editable draft may leave this page. The receiver must check isCurrent
    // before applying it and must not copy confirmation or arm a formal run.
    internal Func<PcrClanGuideDocument, PcrClanManualTeam, Func<bool>, Task>? LoadManualDraft { get; init; }
    internal event EventHandler? ManualModeChanged;
    internal bool ManualActive { get; private set; }

    private Control CreateManualSearch()
    {
        var panel = new StackPanel { Spacing = 6 };
        var actions = new WrapPanel();
        manualFind = Button(PcrText.T("pcr.clan.daily.plan.view.manual.create_manual_search"), () => _ = PreviewManualAsync());
        manualFind.Classes.Add("Flat");
        manualFind.Classes.Add("Rounded");
        manualClose = Button(PcrText.T("pcr.clan.daily.plan.view.manual.create_manual_search_2"), CloseManual);
        manualClose.IsVisible = false;
        actions.Children.Add(manualFind);
        actions.Children.Add(new TextBlock { Text = PcrText.T("pcr.clan.daily.plan.view.manual.create_manual_search_3"), VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(4, 0, 6, 0) });
        AutomationProperties.SetName(manualPhase, PcrText.T("pcr.clan.daily.plan.view.manual.create_manual_search_4"));
        AutomationProperties.SetName(manualRound, PcrText.T("pcr.clan.daily.plan.view.manual.create_manual_search_5"));
        manualPhase.Margin = manualRound.Margin = new Thickness(0, 0, 8, 3);
        actions.Children.Add(manualPhase);
        actions.Children.Add(manualRound);
        actions.Children.Add(Button(PcrText.T("pcr.clan.daily.plan.view.manual.create_manual_search_6"), PickManualBundles));
        actions.Children.Add(manualClose);
        panel.Children.Add(actions);
        var bosses = new WrapPanel();
        foreach (var boss in manualBosses)
        {
            bosses.Children.Add(boss);
            boss.IsCheckedChanged += (_, _) => ManualFiltersChanged();
        }
        panel.Children.Add(bosses);
        AutomationProperties.SetName(manualHint, PcrText.T("pcr.clan.daily.plan.view.manual.create_manual_search_7"));
        panel.Children.Add(manualHint);
        panel.Children.Add(manualFiles);
        manualFiles.IsVisible = false;
        manualPhase.SelectionChanged += (_, _) =>
        {
            phasePending = false;
            ManualFiltersChanged();
        };
        manualRound.PropertyChanged += (_, change) => { if (change.Property == TextBox.TextProperty) ManualFiltersChanged(); };
        AutomationProperties.SetName(manualStatus, PcrText.T("pcr.clan.daily.plan.view.manual.create_manual_search_8"));
        manualStatus.IsVisible = false;
        panel.Children.Add(manualStatus);
        panel.Children.Add(manualResult);
        manualExpiry.Tick += (_, _) =>
        {
            CancelPendingLoad();
            manualStatus.Text = PcrText.T("pcr.clan.daily.plan.view.manual.create_manual_search_9");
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
                Title = PcrText.T("pcr.clan.daily.plan.view.manual.pick_manual_bundles"), AllowMultiple = true,
                FileTypeFilter = new[] { new FilePickerFileType(PcrText.T("pcr.clan.daily.plan.view.manual.pick_manual_bundles_2")) { Patterns = new[] { "*.json" } } }
            });
            if (files.Count == 0) return;
            var paths = files.Select(f => f.TryGetLocalPath() ?? throw new InvalidDataException("只能选择本机作业包。")).ToArray();
            manualBundles.UnionWith(paths);
            if (manualBusy) CancelPendingLoad();
            manualFiles.IsVisible = true;
            manualFiles.Text = PcrText.T("pcr.clan.daily.plan.view.manual.pick_manual_bundles_3", manualBundles.Count);
            await PreviewManualAsync();
        }
        catch (Exception ex)
        {
            SetManualActive(true);
            CancelPendingLoad();
            manualStatus.Text = PcrText.T("pcr.clan.daily.plan.view.manual.pick_manual_bundles_4", ex.Message);
        }
    }

    private void ManualFiltersChanged()
    {
        if (!ManualActive) return;
        CancelPendingLoad();
        manualStatus.Text = PcrText.T("pcr.clan.daily.plan.view.manual.manual_filters_changed");
    }

    internal void OpenPlanningPage()
    {
        if (!planningPageOpen)
        {
            planningPageOpen = true;
            phasePending = true;
        }
        if (!guideLoading) RefreshManualContext();
    }

    internal void LeavePlanningPage() => planningPageOpen = false;

    private void RefreshManualContext()
    {
        var current = recommendationContext();
        manualHint.Text = string.IsNullOrWhiteSpace(current.SnapshotPath)
            ? PcrText.T("pcr.clan.daily.plan.view.manual.refresh_manual_context")
            : ManualSearchHint;
        // A load may finish after the player chose a phase. Only seed it once per visit.
        if (!phasePending) return;
        phasePending = false;
        manualPhase.SelectedItem = (current.Job["phase"]?.ToString().Trim().ToUpperInvariant()) switch
        {
            "B" => "B", "C" or "BC" => "C", "E" => "E", _ => "D"
        };
    }

    internal void SetGuideLoading(bool loading)
    {
        guideLoading = loading;
        manualFind.IsEnabled = !loading && !manualBusy;
        if (!loading && planningPageOpen) RefreshManualContext();
    }

    internal void ShowManualInputError(string error)
    {
        if (planningPageOpen) RefreshManualContext();
        if (ManualActive) manualStatus.Text = PcrText.T("pcr.clan.daily.plan.view.manual.show_manual_input_error", error);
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
        if (ManualActive) manualStatus.Text = PcrText.T("pcr.clan.daily.plan.view.manual.clear_manual_result");
    }

    internal Task PreviewManualAsync() => ReadManualAsync(null);

    private Task ReadManualAsync(PcrClanManualMatch? previous, Dictionary<string, string>? previousProofs = null,
        string? draftKey = null, PcrClanManualQuery? adjustments = null)
    {
        if (manualBusy || guideLoading) return pendingLoad;
        if (!planningPageOpen) OpenPlanningPage();
        var version = BeginOperation();
        SetManualActive(true);
        var text = manualRound.Text?.Trim();
        var query = new PcrClanManualQuery((string?)manualPhase.SelectedItem ?? "",
            string.IsNullOrEmpty(text) ? null : int.TryParse(text, NumberStyles.None, CultureInfo.InvariantCulture, out var round) ? round : 0,
            manualBosses.Select((boss, i) => boss.IsChecked == true ? 1 << i : 0).Sum());
        if (adjustments != null) query = query with
        {
            ExcludedTeams = adjustments.ExcludedTeams,
            OriginalTeamKeys = adjustments.OriginalTeamKeys
        };
        var extra = manualBundles.ToArray();
        var current = recommendationContext();
        var now = DateTimeOffset.Now;
        var cancellation = previewCancellation = new CancellationTokenSource();
        manualFind.IsEnabled = false;
        manualBusy = true;
        manualStatus.Text = previous == null ? PcrText.T("pcr.clan.daily.plan.view.manual.read_manual_async_2") : PcrText.T("pcr.clan.daily.plan.view.manual.read_manual_async");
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
                    if (previous != null) result = RebindManual(result, previous, draftKey);
                    if (draftKey != null) return result;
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
                await Dispatcher.UIThread.InvokeAsync(async () =>
                {
                    if (version != loadVersion || !ManualActive) return;
                    var selected = recommendationContext();
                    if (current.SnapshotSha256 != selected.SnapshotSha256 || current.SnapshotPath != selected.SnapshotPath
                        || current.BundlePath != selected.BundlePath || current.BundleSha256 != selected.BundleSha256)
                        throw new InvalidDataException("账号或作业已改变，请重新配队。");
                    if (draftKey != null)
                    {
                        var apply = LoadManualDraft ?? throw new InvalidOperationException("当前页面无法载入草稿。");
                        var team = match.Teams.Single(t => t.Key == draftKey);
                        var until = ManualValidUntil(match.ExpiresAt, now, previousProofs != null);
                        bool IsCurrent() => version == Volatile.Read(ref loadVersion) && DateTimeOffset.Now < until;
                        if (!IsCurrent()) throw new InvalidDataException("资料已过期，请重新配队。");
                        await apply(current, team, IsCurrent);
                        // A successful handoff closes this view. The editor may
                        // decline a draft if its own load or our result expired.
                        if (version == loadVersion && ManualActive)
                            throw new InvalidDataException("资料已变更或过期，草稿未载入。请重新配队。");
                        return;
                    }
                    ShowManual(match, images, portraits, previousProofs, current, query);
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
                    manualStatus.Text = PcrText.T("pcr.clan.daily.plan.view.manual.complete", ex.Message);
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

    // Transfer only the chosen target, never a cached roster or an old review.
    private static PcrClanManualMatch RebindManual(PcrClanManualMatch fresh, PcrClanManualMatch previous, string? draftKey)
    {
        if (previous.ExpiresAt <= DateTimeOffset.Now) throw new InvalidDataException("账号资料或配队已过期，请重新配队。");
        if (fresh.Fingerprint != previous.Fingerprint ||
            !fresh.Teams.Select(row => row.Key).SequenceEqual(previous.Teams.Select(row => row.Key)))
            throw new InvalidDataException("资料、作业或装备要求已改变，请重新配队。");
        return fresh with
        {
            ExpiresAt = fresh.ExpiresAt < previous.ExpiresAt ? fresh.ExpiresAt : previous.ExpiresAt,
            Teams = fresh.Teams.Select((team, index) =>
            {
                if (draftKey != null && team.Key != draftKey) return team;
                if (previous.Teams[index].Boss is not int boss || boss is < 1 or > 5)
                    throw new InvalidDataException("请先选择目标 BOSS。");
                if (team.Generic) return team.BoundTo(boss);
                if (team.Boss != boss) throw new InvalidDataException("目标 BOSS 已改变，请重新配队。");
                return team;
            }).ToArray()
        };
    }

    internal static DateTimeOffset ManualValidUntil(DateTimeOffset expires, DateTimeOffset now, bool confirmed)
    {
        var day = now.ToOffset(TimeSpan.FromHours(8)).AddHours(-5);
        var limit = new DateTimeOffset(day.Year, day.Month, confirmed ? day.Day : 1, 5, 0, 0, day.Offset);
        limit = confirmed ? limit.AddDays(1) : limit.AddMonths(1);
        return expires < limit ? expires : limit;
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
        var lineup = new WrapPanel { ItemWidth = 192 };
        foreach (var member in team.Roster)
        {
            var cell = new Grid { ColumnDefinitions = new ColumnDefinitions("Auto,*"), Margin = new Thickness(0, 2, 6, 4) };
            if (portraits.TryGetValue(member.UnitId, out var portrait))
                cell.Children.Add(new Image { Source = portrait, Width = 36, Height = 36, Margin = new Thickness(0, 0, 6, 0) });
            var text = new StackPanel();
            text.Children.Add(Note(member.Name));
            var settings = Note(member.StarMismatch || member.SetProposal && member.AccountStars
                ? member.Settings.Replace(" · SET ", Environment.NewLine + "SET ", StringComparison.Ordinal) : member.Settings);
            if (member.StarMismatch) settings.FontWeight = FontWeight.SemiBold;
            text.Children.Add(settings);
            Grid.SetColumn(text, 1);
            cell.Children.Add(text);
            AutomationProperties.SetName(cell, member.Name + " " + member.Settings);
            lineup.Children.Add(cell);
        }
        return lineup;
    }

    private static Expander ManualOriginal(PcrClanManualTeam team, Bitmap image, bool confirmed)
    {
        var details = new StackPanel { Spacing = 5 };
        var check = team.Review.Except(team.GrowthWarnings).ToArray();
        if (check.Length > 0) details.Children.Add(Note(string.Join(Environment.NewLine, check)));
        details.Children.Add(Note(team.Origin));
        details.Children.Add(new Image { Source = image, Stretch = Stretch.Uniform,
            StretchDirection = StretchDirection.DownOnly, MaxHeight = 680 });
        var label = check.Length > 0 ? PcrText.T("pcr.clan.daily.plan.view.manual.manual_original_2") : PcrText.T("pcr.clan.daily.plan.view.manual.manual_original");
        var damage = team.Damage is long value ? PcrText.T("pcr.clan.daily.plan.view.manual.manual_original_3", value.ToString("N0")) : PcrText.T("pcr.clan.daily.plan.view.manual.manual_original_4");
        return new Expander { Header = $"{label} · {damage}", Content = details,
            IsExpanded = team.NeedsReview && !confirmed && !team.Generic };
    }

    private async Task CopyManualAsync(string summary, TextBlock feedback)
    {
        try
        {
            var clipboard = TopLevel.GetTopLevel(this)?.Clipboard ?? throw new InvalidOperationException();
            await clipboard.SetTextAsync(summary);
            feedback.Text = PcrText.T("pcr.clan.daily.plan.view.manual.copy_manual_async");
        }
        catch (Exception)
        {
            feedback.Text = PcrText.T("pcr.clan.daily.plan.view.manual.copy_manual_async_2");
        }
    }

    private void ShowManual(PcrClanManualMatch result, IReadOnlyDictionary<string, Bitmap> images,
        IReadOnlyDictionary<int, Bitmap> portraits, Dictionary<string, string>? previousProofs, PcrClanGuideDocument current,
        PcrClanManualQuery query)
    {
        var confirmed = previousProofs != null;
        var proofs = previousProofs ?? new Dictionary<string, string>();
        var waiting = new Dictionary<string, (TextBlock Title, string Prefix)>();
        var now = DateTimeOffset.Now;
        var validUntil = ManualValidUntil(result.ExpiresAt, now, confirmed);
        if (validUntil <= now || result.Period != PcrClanManualQuery.PeriodAt(now))
            throw new InvalidDataException("账号资料过期或已换期。请重新配队。");
        manualExpiry.Interval = validUntil - now;
        manualExpiry.Start();
        manualStatus.Text = PcrText.T("pcr.clan.daily.plan.view.manual.show_manual", result.Period, result.Account) + (confirmed
            ? PcrText.T("pcr.clan.daily.plan.view.manual.show_manual_2", result.Rounds) : result.Summary);
        var teams = result.Teams.ToArray();
        var pending = new List<CheckBox>();
        var summary = new SelectableTextBlock { TextWrapping = TextWrapping.Wrap };
        var feedback = Note("");
        var viewVersion = loadVersion;
        PcrClanManualMatch Selection() => result with { Teams = teams.ToArray(), ExpiresAt = validUntil };
        bool Complete() => teams.Length == 3 && teams.All(t => t.Boss.HasValue) && pending.All(check => check.IsChecked == true);
        var confirm = Button(PcrText.T("pcr.clan.daily.plan.view.manual.show_manual_3"), () =>
        {
            if (viewVersion == loadVersion && Complete())
                _ = ReadManualAsync(Selection(), new Dictionary<string, string>(proofs), adjustments: query);
        });
        void RefreshSelection()
        {
            confirm.IsEnabled = Complete();
            feedback.Text = "";
            if (teams.Length == 3) summary.Text = Selection().TeamText(confirmed);
        }
        // These changes belong only to the visible result. Switching accounts,
        // changing filters or running a fresh search discards the entire chain.
        void Rematch(PcrClanManualQuery next)
        {
            if (viewVersion == loadVersion && DateTimeOffset.Now < validUntil)
                _ = ReadManualAsync(null, adjustments: next);
        }
        void Replace(IReadOnlyList<int[]> excluded) => Rematch(query with { ExcludedTeams = excluded });
        var omitted = query.ExcludedTeams;
        var originals = query.OriginalTeamKeys;
        if (originals.Count > 0)
        {
            var notice = new WrapPanel();
            notice.Children.Add(new TextBlock { Text = PcrText.T("pcr.clan.daily.plan.view.manual.show_manual_4", originals.Count),
                VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(0, 0, 8, 3) });
            notice.Children.Add(Button(PcrText.T("pcr.clan.daily.plan.view.manual.show_manual_5"), () =>
                Rematch(query with { OriginalTeamKeys = new HashSet<string>(StringComparer.Ordinal) })));
            manualResult.Children.Add(notice);
        }
        if (!confirmed && omitted.Count > 0)
        {
            var restore = new WrapPanel();
            restore.Children.Add(new TextBlock { Text = PcrText.T("pcr.clan.daily.plan.view.manual.show_manual_6", omitted.Count),
                VerticalAlignment = VerticalAlignment.Center, Margin = new Thickness(0, 0, 8, 3) });
            restore.Children.Add(Button(PcrText.T("pcr.clan.daily.plan.view.manual.show_manual_7"), () => Replace(omitted.Take(omitted.Count - 1).ToArray())));
            if (omitted.Count > 1) restore.Children.Add(Button(PcrText.T("pcr.clan.daily.plan.view.manual.show_manual_8"), () => Replace(Array.Empty<int[]>())));
            manualResult.Children.Add(restore);
        }
        if (teams.Length > 0 && LoadManualDraft != null)
            manualResult.Children.Add(Note(PcrText.T("pcr.clan.daily.plan.view.manual.show_manual_9")));
        if (teams.Any(t => t.CanRestoreGeneric))
            manualResult.Children.Add(Note(PcrText.T("pcr.clan.daily.plan.view.manual.show_manual_10")));
        for (var index = 0; index < result.Teams.Length; index++)
        {
            var slot = index;
            var team = result.Teams[index];
            // Confirming cancels the preview's reader. Recheck only the labels it hadn't finished.
            var readProof = !proofs.ContainsKey(team.Key) && !team.NeedsReview && !originals.Contains(team.Key)
                && !string.IsNullOrEmpty(team.Source.ConfirmedFor);
            var statusLabel = team.NeedsReview ? (confirmed ? PcrText.T("pcr.clan.daily.plan.view.manual.show_manual_12") : PcrText.T("pcr.clan.daily.plan.view.manual.show_manual_11"))
                : readProof ? PcrText.T("pcr.clan.daily.plan.view.manual.show_manual_14") : proofs.GetValueOrDefault(team.Key, PcrText.T("pcr.clan.daily.plan.view.manual.show_manual_13"));
            string Prefix()
            {
                var item = teams[slot];
                var label = item.Generic && !item.Boss.HasValue
                    ? PcrText.T("pcr.clan.daily.plan.view.manual.prefix", item.Phase, item.Label[item.Target.Length..]) : item.Label;
                return PcrText.T("pcr.clan.daily.plan.view.manual.prefix_2", slot + 1, label);
            }
            var prefix = Prefix();
            var title = Note(prefix + statusLabel);
            if (readProof) waiting[team.Key] = (title, prefix);
            title.FontWeight = FontWeight.SemiBold;
            title.FontSize = 15;
            var group = new StackPanel { Spacing = 4, Margin = new Thickness(0, 4, 0, 4) };
            group.Children.Add(title);
            group.Children.Add(ManualLineup(team, portraits));
            var mismatch = team.HasStarMismatch ? PcrText.T("pcr.clan.daily.plan.view.manual.show_manual_15") : "";
            group.Children.Add(Note(team.Operations + mismatch));
            if (team.GrowthWarnings.Length > 0)
                group.Children.Add(Note(string.Join(Environment.NewLine, team.GrowthWarnings)));
            group.Children.Add(ManualOriginal(team, images[team.ImagePath], confirmed));
            var row = new WrapPanel();
            CheckBox? check = null;
            bool DraftReady() => teams[slot].Boss.HasValue && (check == null || check.IsChecked == true);
            var draft = Button(PcrText.T("pcr.clan.daily.plan.view.manual.show_manual_16", slot + 1), () =>
            {
                if (viewVersion == loadVersion && DraftReady())
                    _ = ReadManualAsync(Selection(), draftKey: team.Key, adjustments: query);
            });
            if (team.Generic && !confirmed)
            {
                var choices = Enumerable.Range(1, 5).Where(boss => (team.AllowedBossMask & (1 << (boss - 1))) != 0).ToArray();
                var target = new ComboBox { PlaceholderText = PcrText.T("pcr.clan.daily.plan.view.manual.show_manual_17"), MinWidth = 150, MaxDropDownHeight = 300, Margin = new Thickness(0, 0, 8, 3),
                    ItemsSource = choices.Select(boss => $"{manualPhase.SelectedItem}{boss}").ToArray(), SelectedIndex = -1 };
                AutomationProperties.SetName(target, PcrText.T("pcr.clan.daily.plan.view.manual.show_manual_18", slot + 1));
                target.SelectionChanged += (_, _) =>
                {
                    if (viewVersion != loadVersion) return;
                    var selected = target.SelectedIndex;
                    teams[slot] = selected >= 0 && selected < choices.Length ? team.BoundTo(choices[selected]) : team;
                    title.Text = Prefix() + statusLabel;
                    if (check != null)
                    {
                        check.IsChecked = false;
                        check.IsEnabled = teams[slot].Boss.HasValue;
                    }
                    draft.IsEnabled = DraftReady();
                    RefreshSelection();
                };
                row.Children.Add(target);
            }
            if (team.NeedsReview && !confirmed)
            {
                check = new CheckBox { Content = PcrText.T("pcr.clan.daily.plan.view.manual.show_manual_19", slot + 1), IsEnabled = team.Boss.HasValue,
                    Margin = new Thickness(0, 0, 8, 3) };
                check.IsCheckedChanged += (_, _) =>
                {
                    draft.IsEnabled = DraftReady();
                    RefreshSelection();
                };
                pending.Add(check);
                row.Children.Add(check);
            }
            if (team.CanRestoreGeneric)
            {
                var restore = Button(PcrText.T("pcr.clan.daily.plan.view.manual.show_manual_20"), () => Rematch(query with
                {
                    OriginalTeamKeys = new HashSet<string>(originals, StringComparer.Ordinal) { team.Key }
                }));
                AutomationProperties.SetName(restore, PcrText.T("pcr.clan.daily.plan.view.manual.show_manual_21", slot + 1));
                ToolTip.SetTip(restore, PcrText.T("pcr.clan.daily.plan.view.manual.show_manual_22"));
                row.Children.Add(restore);
            }
            if (LoadManualDraft != null)
            {
                draft.IsEnabled = DraftReady();
                row.Children.Add(draft);
            }
            if (!confirmed)
            {
                var replace = Button(PcrText.T("pcr.clan.daily.plan.view.manual.show_manual_23"), () => Replace(omitted.Append(team.Units.ToArray()).ToArray()));
                AutomationProperties.SetName(replace, PcrText.T("pcr.clan.daily.plan.view.manual.show_manual_24", slot + 1));
                ToolTip.SetTip(replace, PcrText.T("pcr.clan.daily.plan.view.manual.show_manual_25"));
                row.Children.Add(replace);
            }
            if (row.Children.Count > 0) group.Children.Add(row);
            if (confirmed && team.Boss is int boss) group.Children.Add(CarryPanel(result, team, index, boss, query.Round));
            manualResult.Children.Add(group);
        }
        RefreshSelection();
        if (result.Teams.Length > 0)
        {
            manualResult.Children.Add(Note(PcrText.T("pcr.clan.daily.plan.view.manual.show_manual_26")));
            if (result.Teams.Length == 3)
            {
                var actions = new WrapPanel();
                if (!confirmed) actions.Children.Add(confirm);
                feedback.VerticalAlignment = VerticalAlignment.Center;
                actions.Children.Add(Button(PcrText.T("pcr.clan.daily.plan.view.manual.show_manual_27"), () => _ = CopyManualAsync(summary.Text ?? "", feedback)));
                actions.Children.Add(feedback);
                manualResult.Children.Add(actions);
                manualResult.Children.Add(new Expander { Header = PcrText.T("pcr.clan.daily.plan.view.manual.show_manual_28"), Content = summary });
            }
        }
        if (!string.IsNullOrWhiteSpace(result.Exclusions))
            manualResult.Children.Add(new Expander { Header = PcrText.T("pcr.clan.daily.plan.view.manual.show_manual_29"), IsExpanded = result.Teams.Length < 3, Content = Note(result.Exclusions) });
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
        // The match has one phase, even if the editor is still showing another source.
        var phase = result.Teams[0].Phase;
        var context = new PcrClanGuideDocument { SnapshotPath = current.SnapshotPath, SnapshotSha256 = current.SnapshotSha256 };
        context.Job["period"] = result.Period;
        try
        {
            var records = await Task.Run(() => PcrClanDailyPlan.ManualProofStatus(references, phase, context, guideStatePath,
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
                    proofs[key] = records.GetValueOrDefault(key, PcrText.T("pcr.clan.daily.plan.manual.proof.manual_result"));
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
