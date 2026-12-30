using System;
using System.IO;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using Avalonia.Threading;
using Avalonia;
using Avalonia.Controls;
using Avalonia.Layout;
using Avalonia.Media;
using Newtonsoft.Json;

namespace MFAAvalonia.Pcr;

public sealed partial class PcrClanDailyPlanView : UserControl
{
    private readonly string repository, statePath, configDirectory, guideStatePath;
    private readonly Func<PcrClanGuideDocument> capture;
    private readonly Func<PcrClanGuideDocument> recommendationContext;
    private readonly Func<bool> hasCurrentConfirmation;
    private readonly Action<PcrClanGuideDocument, string?>? loadCurrent;
    private readonly Func<PcrClanGuideDocument, string?, Func<bool>, Task>? loadCurrentAsync;
    private readonly SemaphoreSlim loadGate = new(1, 1);
    private int loadVersion;
    private Task pendingLoad = Task.CompletedTask;
    public Task PendingLoad => pendingLoad;
    public bool IsLoading => !pendingLoad.IsCompleted;
    private PcrClanDailyPlanDocument document = new();
    private string? loadedHash;
    private bool loaded;
    private readonly TextBlock[] slots = Enumerable.Range(1, 3).Select(_ => Note("")).ToArray();
    private readonly TextBlock warnings = Note("");
    private readonly TextBlock status = Note("");
    private static readonly string ThreeReviewed = PcrText.T("pcr.clan.daily.plan.view.pcr_clan_daily_plan_view");
    private readonly TextBlock candidateSummary = Note("");
    private readonly ContentControl trialActions = new();
    private readonly ComboBox lockSlot = new() { ItemsSource = new[] { PcrText.T("pcr.clan.daily.plan.view.pcr_clan_daily_plan_view_2"), PcrText.T("pcr.clan.daily.plan.view.pcr_clan_daily_plan_view_3"), PcrText.T("pcr.clan.daily.plan.view.pcr_clan_daily_plan_view_4"), PcrText.T("pcr.clan.daily.plan.view.pcr_clan_daily_plan_view_5") }, SelectedIndex = 0 };
    private readonly Button recommend, saveCandidate;
    private CancellationTokenSource? previewCancellation;
    private int recommendationSaveVersion = -1;
    internal PcrClanProofReader? ProofReader { get; init; }
    internal Func<PcrClanGuideDocument, string?, Func<bool>, Task>? LoadTrial { get; init; }
    private PcrClanDailyPlanDocument? candidate;
    public string StatusText => (ManualActive ? manualStatus.Text : status.Text) ?? "";
    public string[] SlotTexts => slots.Select(s => s.Text ?? "").ToArray();
    public PcrClanDailyPlanView(string repository, string statePath, string configDirectory, string guideStatePath, Func<PcrClanGuideDocument> capture, Func<bool> hasCurrentConfirmation, Action<PcrClanGuideDocument, string?>? loadCurrent = null, Func<PcrClanGuideDocument, string?, Func<bool>, Task>? loadCurrentAsync = null)
        : this(repository, statePath, configDirectory, guideStatePath, capture, hasCurrentConfirmation, loadCurrent, loadCurrentAsync, capture) { }

    internal PcrClanDailyPlanView(string repository, string statePath, string configDirectory, string guideStatePath, Func<PcrClanGuideDocument> capture, Func<bool> hasCurrentConfirmation, Action<PcrClanGuideDocument, string?>? loadCurrent, Func<PcrClanGuideDocument, string?, Func<bool>, Task>? loadCurrentAsync, Func<PcrClanGuideDocument> recommendationContext)
    {
        this.repository = Path.GetFullPath(repository); this.statePath = Path.GetFullPath(statePath); this.configDirectory = Path.GetFullPath(configDirectory);
        this.guideStatePath = Path.GetFullPath(guideStatePath); this.capture = capture; this.hasCurrentConfirmation = hasCurrentConfirmation; this.loadCurrent = loadCurrent; this.loadCurrentAsync = loadCurrentAsync;
        this.recommendationContext = recommendationContext;
        var panel = new StackPanel { Spacing = 8 };
        panel.Children.Add(CreateManualSearch());
        var presetsStart = panel.Children.Count;
        var recommendations = new WrapPanel();
        Avalonia.Automation.AutomationProperties.SetName(lockSlot, PcrText.T("pcr.clan.daily.plan.view.pcr_clan_daily_plan_view_6"));
        recommendations.Children.Add(lockSlot);
        recommend = Button(PcrText.T("pcr.clan.daily.plan.view.pcr_clan_daily_plan_view_7"), () => _ = PreviewRecommendationAsync(lockSlot.SelectedIndex > 0 ? lockSlot.SelectedIndex : null));
        recommendations.Children.Add(recommend);
        saveCandidate = Button(PcrText.T("pcr.clan.daily.plan.view.pcr_clan_daily_plan_view_8"), () => _ = SaveRecommendationAsync());
        saveCandidate.IsEnabled = false;
        recommendations.Children.Add(saveCandidate);
        panel.Children.Add(recommendations);
        panel.Children.Add(status);
        panel.Children.Add(candidateSummary);
        panel.Children.Add(trialActions);
        for (var n = 1; n <= 3; n++)
        {
            var slot = n;
            var row = new StackPanel { Spacing = 4 };
            slots[n - 1].FontWeight = FontWeight.SemiBold;
            row.Children.Add(slots[n - 1]);
            var controls = new WrapPanel();
            controls.Children.Add(Button(PcrText.T("pcr.clan.daily.plan.view.pcr_clan_daily_plan_view_9", n), () => _ = AssignCurrentAsync(slot)));
            controls.Children.Add(Button(PcrText.T("pcr.clan.daily.plan.view.pcr_clan_daily_plan_view_10", n), () => _ = LoadSlotAsync(slot)));
            controls.Children.Add(Button(PcrText.T("pcr.clan.daily.plan.view.pcr_clan_daily_plan_view_11", n), () => _ = ClearSlotAsync(slot))); row.Children.Add(controls); panel.Children.Add(row);
        }
        panel.Children.Add(warnings);
        var requirements = new Expander { Header = PcrText.T("pcr.clan.daily.plan.view.pcr_clan_daily_plan_view_12") };
        requirements.PropertyChanged += (_, e) =>
        {
            if (e.Property != Expander.IsExpandedProperty || !requirements.IsExpanded) return;
            var editor = (PcrClanRecommendationRequirementsView)(requirements.Content ??= new PcrClanRecommendationRequirementsView(
                this.repository, this.configDirectory, this.guideStatePath, this.recommendationContext, CancelPendingLoad));
            _ = editor.ReloadAsync();
        };
        panel.Children.Add(requirements);
        var calculator = new Expander { Header = PcrText.T("pcr.clan.daily.plan.view.pcr_clan_daily_plan_view_13") };
        calculator.PropertyChanged += (_, e) =>
        {
            if (e.Property == Expander.IsExpandedProperty && calculator.IsExpanded)
                calculator.Content ??= PcrClanTrialCalculator.CreateSettingsView(this.repository, this.configDirectory, CancelPendingLoad);
        };
        panel.Children.Add(calculator);
        lockSlot.SelectionChanged += (_, _) => CancelPendingLoad();
        var actions = new WrapPanel(); actions.Children.Add(Button(PcrText.T("pcr.clan.daily.plan.view.pcr_clan_daily_plan_view_14"), () => _ = ReviewThreeAsync())); actions.Children.Add(Button(PcrText.T("pcr.clan.daily.plan.view.pcr_clan_daily_plan_view_15"), () => _ = ReloadAsync())); panel.Children.Add(actions);
        panel.Children.Add(new Expander
        {
            Header = PcrText.T("pcr.clan.daily.plan.view.pcr_clan_daily_plan_view_16"),
            Content = Note(PcrText.T("pcr.clan.daily.plan.view.pcr_clan_daily_plan_view_17"))
        });
        presetControls = panel.Children.Skip(presetsStart).ToArray();
        Content = panel;
    }
    internal Control CreateSimulationSelector()
    {
        var list = new StackPanel { Spacing = 6 };
        list.Children.Add(Note(PcrText.T("pcr.clan.daily.plan.view.create_simulation_selector")));
        for (var index = 0; index < slots.Length; index++)
        {
            var slot = index + 1;
            var source = slots[index];
            var label = Note("");
            label.VerticalAlignment = VerticalAlignment.Center;
            label.Bind(TextBlock.TextProperty, source.GetObservable(TextBlock.TextProperty));
            var load = Button(PcrText.T("pcr.clan.daily.plan.view.create_simulation_selector_2", slot), () => _ = LoadSlotAsync(slot));
            load.IsEnabled = document.Slots.Any(entry => entry.Slot == slot);
            source.PropertyChanged += (_, change) =>
            {
                if (change.Property == TextBlock.TextProperty)
                    load.IsEnabled = document.Slots.Any(entry => entry.Slot == slot);
            };
            var row = new Grid { ColumnDefinitions = new ColumnDefinitions("Auto,*"), ColumnSpacing = 4 };
            row.Children.Add(load);
            Grid.SetColumn(label, 1);
            row.Children.Add(label);
            list.Children.Add(row);
        }
        var feedback = Note("");
        feedback.Bind(TextBlock.TextProperty, status.GetObservable(TextBlock.TextProperty));
        list.Children.Add(feedback);
        return list;
    }
    private static TextBlock Note(string text) => new() { Text = text, TextWrapping = TextWrapping.Wrap };
    private Button Button(string label, Action action)
    {
        var button = new Button { Content = label, Margin = new Thickness(0, 0, 8, 3) };
        Avalonia.Automation.AutomationProperties.SetName(button, label);
        button.Click += (_, _) => { try { action(); } catch (Exception ex) { status.Text = PcrText.T("pcr.axis.view.button", ex.Message); } }; return button;
    }
    private PcrClanDailyPlanDocument Copy() => JsonConvert.DeserializeObject<PcrClanDailyPlanDocument>(JsonConvert.SerializeObject(document))!;
    private void Refresh()
    {
        var review = PcrClanDailyPlan.Review(document, guideStatePath, configDirectory, repository, DateTimeOffset.Now);
        for (var index = 0; index < 3; index++) slots[index].Text = review.Slots[index];
        warnings.Text = string.Join(Environment.NewLine, review.Warnings);
    }
    private void Persist(PcrClanDailyPlanDocument value)
    {
        if (!loaded) throw new InvalidOperationException("原预设尚未成功载入，禁止覆盖。请保留原文件并重读。");
        loadedHash = PcrClanDailyPlan.Save(value, statePath, loadedHash); document = value; Refresh();
    }
    public void AssignCurrent(int slot)
    {
        CancelPendingLoad();
        if (!hasCurrentConfirmation()) throw new InvalidOperationException("请先核对并保存当前五人和操作，再设定目标。");
        var value = Copy(); PcrClanDailyPlan.Assign(value, slot, capture(), guideStatePath, configDirectory, repository, DateTimeOffset.Now);
        Persist(value); status.Text = PcrText.T("pcr.clan.daily.plan.view.assign_current", slot);
    }
    public void ClearSlot(int slot)
    { CancelPendingLoad(); var value = Copy(); PcrClanDailyPlan.Clear(value, slot); Persist(value); status.Text = PcrText.T("pcr.clan.daily.plan.view.clear_slot", slot); }
    public void LoadSlot(int slot)
    {
        CancelPendingLoad();
        if (!loaded || loadCurrent == null) throw new InvalidOperationException("当前预设尚不可载入，请重新读取。");
        if (PcrClanGuide.Stamp(statePath) != loadedHash) throw new IOException("三刀预设已被其他窗口修改，请重新读取；当前队伍未改变。");
        var value = PcrClanDailyPlan.Load(document, slot, guideStatePath, configDirectory, repository, DateTimeOffset.Now, out var guideHash);
        if (PcrClanGuide.Stamp(statePath) != loadedHash) throw new IOException("三刀预设在载入时发生变化；当前队伍未改变。");
        loadCurrent(value, guideHash);
        status.Text = PcrText.T("pcr.clan.daily.plan.view.load_slot", slot);
    }
    public void ReviewThree()
    {
        CancelPendingLoad();
        _ = PcrClanDailyPlan.Review(document, guideStatePath, configDirectory, repository, DateTimeOffset.Now, true); Refresh();
        status.Text = ThreeReviewed;
    }
    public void Reload()
    {
        CancelPendingLoad();
        loaded = false;
        try
        {
            document = PcrClanDailyPlan.Read(statePath, out loadedHash); Refresh(); loaded = true;
            status.Text = PcrText.T("pcr.clan.daily.plan.view.reload", document.Slots.Count);
        }
        catch (Exception ex) { status.Text = PcrText.T("pcr.axis.view.load_saved_state_2", ex.Message); }
    }
    public Task LoadSlotAsync(int slot) => LoadTeamAsync(slot, null);

    private Task LoadTeamAsync(int slot, PcrClanTrialChoice? trial)
    {
        var version = BeginOperation(); status.Text = PcrText.T("pcr.clan.daily.plan.view.load_team_async");
        return pendingLoad = Complete();
        async Task Complete()
        {
            await loadGate.WaitAsync().ConfigureAwait(false);
            try
            {
                if (version != Volatile.Read(ref loadVersion)) return;
                var apply = trial == null ? loadCurrentAsync : LoadTrial;
                if (!loaded || apply == null) throw new InvalidOperationException("当前预设尚不可载入，请重新读取。");
                var current = Copy(); var expected = loadedHash;
                if (trial != null)
                {
                    var reference = trial.Reference;
                    current = new();
                    current.Slots.Add(new() { Slot = slot, BundlePath = reference.BundlePath, BundleSha256 = reference.BundleSha256,
                        JobId = reference.JobId, ConfirmedFor = reference.ConfirmedFor, MaterialSha256 = reference.MaterialSha256 });
                }
                var result = await Task.Run(() =>
                {
                    if (PcrClanGuide.Stamp(statePath) != expected) throw new IOException("三刀预设已被其他窗口修改，请重新读取；当前队伍未改变。");
                    var value = PcrClanDailyPlan.Load(current, slot, guideStatePath, configDirectory, repository, DateTimeOffset.Now, out var guideHash);
                    if (PcrClanGuide.Stamp(statePath) != expected) throw new IOException("三刀预设在载入时发生变化；当前队伍未改变。");
                    return (value, guideHash);
                }).ConfigureAwait(false);
                if (version != Volatile.Read(ref loadVersion)) return;
                await Dispatcher.UIThread.InvokeAsync(() => apply(result.value, result.guideHash, () => version == Volatile.Read(ref loadVersion)));
                await Dispatcher.UIThread.InvokeAsync(() =>
                {
                    if (version == loadVersion) status.Text = trial == null ? PcrText.T("pcr.clan.daily.plan.view.load_slot", slot)
                        : PcrText.T("pcr.clan.daily.plan.view.complete", trial.Label, PcrClanDailyPlan.TrialBattleSpeed);
                });
            }
            catch (Exception ex) { await Dispatcher.UIThread.InvokeAsync(() => { if (version == loadVersion) status.Text = PcrText.T("pcr.axis.view.button", ex.Message); }); }
            finally { loadGate.Release(); }
        }
    }
    public Task AssignCurrentAsync(int slot)
    {
        var guide = capture();
        if (guide.ConfirmedFor == null) { status.Text = PcrText.T("pcr.clan.daily.plan.view.assign_current_async"); return Task.CompletedTask; }
        return ChangeAsync(value => PcrClanDailyPlan.Assign(value, slot, guide, guideStatePath, configDirectory, repository, DateTimeOffset.Now), PcrText.T("pcr.clan.daily.plan.view.assign_current", slot));
    }
    public Task ClearSlotAsync(int slot) => ChangeAsync(value => PcrClanDailyPlan.Clear(value, slot), PcrText.T("pcr.clan.daily.plan.view.clear_slot", slot));
    private Task ChangeAsync(Action<PcrClanDailyPlanDocument> change, string message)
        => CommitChangeAsync(change, message, false);

    private Task CommitChangeAsync(Action<PcrClanDailyPlanDocument> change, string message, bool savingRecommendation)
    {
        if (!loaded) { status.Text = PcrText.T("pcr.clan.daily.plan.view.commit_change_async"); return Task.CompletedTask; }
        var version = BeginOperation(); status.Text = PcrText.T("pcr.clan.daily.plan.view.commit_change_async_2");
        if (savingRecommendation) recommendationSaveVersion = version;
        return pendingLoad = Complete();
        async Task Complete()
        {
            string? committed = null; PcrClanDailyPlanDocument? committedDocument = null;
            await loadGate.WaitAsync().ConfigureAwait(false);
            try
            {
                if (version != Volatile.Read(ref loadVersion)) return;
                var state = await Dispatcher.UIThread.InvokeAsync(() => (value: Copy(), expected: loadedHash));
                var result = await Task.Run(() =>
                {
                    var guideStamp = savingRecommendation ? PcrClanGuide.Stamp(guideStatePath) : null;
                    change(state.value);
                    string stamp;
                    if (savingRecommendation)
                    {
                        using var guard = new FileStream(guideStatePath + ".lock", FileMode.OpenOrCreate, FileAccess.ReadWrite, FileShare.None);
                        if (PcrClanGuide.Stamp(guideStatePath) != guideStamp) throw new IOException("作业在核对期间已改变，请重新配队。");
                        stamp = Dispatcher.UIThread.Invoke(() =>
                        {
                            if (version != loadVersion) throw new OperationCanceledException("配队条件已改变。");
                            return PcrClanDailyPlan.Save(state.value, statePath, state.expected);
                        });
                    }
                    else stamp = PcrClanDailyPlan.Save(state.value, statePath, state.expected);
                    committed = stamp; committedDocument = state.value;
                    var review = PcrClanDailyPlan.Review(state.value, guideStatePath, configDirectory, repository, DateTimeOffset.Now);
                    return (state.value, stamp, review);
                }).ConfigureAwait(false);
                await Dispatcher.UIThread.InvokeAsync(() =>
                {
                    document = result.value; loadedHash = result.stamp;
                    if (version != loadVersion) return;
                    for (var index = 0; index < 3; index++) slots[index].Text = result.review.Slots[index];
                    warnings.Text = string.Join(Environment.NewLine, result.review.Warnings); status.Text = message;
                });
            }
            catch (Exception ex)
            {
                await Dispatcher.UIThread.InvokeAsync(() =>
                {
                    if (committed != null) { loadedHash = committed; document = committedDocument!; loaded = false; }
                    if (version == loadVersion) status.Text = committed != null ? PcrText.T("pcr.clan.daily.plan.view.complete_2", ex.Message) : PcrText.T("pcr.axis.view.button", ex.Message);
                });
            }
            finally { loadGate.Release(); }
        }
    }
    private int BeginOperation()
    {
        ClearManualResult();
        previewCancellation?.Cancel();
        previewCancellation = null;
        candidate = null;
        candidateSummary.Text = "";
        trialActions.Content = null;
        recommend.IsEnabled = true;
        saveCandidate.IsEnabled = false;
        return ++loadVersion;
    }
    internal void CancelPendingLoad()
    {
        var hadRecommendation = !recommend.IsEnabled || !string.IsNullOrEmpty(candidateSummary.Text) || (recommendationSaveVersion == loadVersion && IsLoading);
        BeginOperation();
        if (hadRecommendation) status.Text = PcrText.T("pcr.clan.daily.plan.view.cancel_pending_load");
    }
    public Task PreviewRecommendationAsync(int? lockedSlot)
    {
        if (!recommend.IsEnabled) return pendingLoad;
        if (!loaded) { status.Text = PcrText.T("pcr.clan.daily.plan.view.preview_recommendation_async"); return Task.CompletedTask; }
        var guide = recommendationContext();
        return ReadReviewAsync(true, false, guide, lockedSlot);
    }
    public Task SaveRecommendationAsync()
    {
        var proposed = candidate;
        if (proposed == null) { status.Text = PcrText.T("pcr.clan.daily.plan.view.save_recommendation_async"); return Task.CompletedTask; }
        var selectedGuide = recommendationContext();
        return CommitChangeAsync(value =>
        {
            PcrClanDailyPlan.ReviewRecommendation(proposed, selectedGuide, guideStatePath, configDirectory, repository, DateTimeOffset.Now, ProofReader);
            value.Slots = proposed.Slots;
        }, PcrText.T("pcr.clan.daily.plan.view.save_recommendation_async_2"), true);
    }
    public Task ReloadAsync() => ReadReviewAsync(false, true);
    public Task ReviewThreeAsync() => ReadReviewAsync(true, false);
    private Task ReadReviewAsync(bool requireThree, bool readFile, PcrClanGuideDocument? guide = null, int? lockedSlot = null)
    {
        var version = BeginOperation();
        var cancellation = guide == null ? null : new CancellationTokenSource();
        previewCancellation = cancellation;
        recommend.IsEnabled = guide == null;
        status.Text = guide == null ? PcrText.T("pcr.clan.daily.plan.view.read_review_async_2") : PcrText.T("pcr.clan.daily.plan.view.read_review_async");
        return pendingLoad = Complete();
        async Task Complete()
        {
            await loadGate.WaitAsync().ConfigureAwait(false);
            try
            {
                if (version != Volatile.Read(ref loadVersion)) return;
                var state = await Dispatcher.UIThread.InvokeAsync(() => (current: Copy(), expected: loadedHash));
                var expected = state.expected;
                var result = await Task.Run(() =>
                {
                    var value = readFile ? PcrClanDailyPlan.Read(statePath, out expected) : state.current;
                    PcrClanRecommendationPreview? preview = null;
                    if (guide != null)
                    {
                        if (PcrClanGuide.Stamp(statePath) != expected) throw new IOException("三刀预设已变化，请重新读取。");
                        preview = PcrClanDailyPlan.EvaluateRecommendation(value, guide, lockedSlot, guideStatePath, configDirectory,
                            repository, DateTimeOffset.Now, ProofReader, cancellationToken: cancellation!.Token);
                        value = preview.Plan;
                    }
                    var review = PcrClanDailyPlan.Review(value, guideStatePath, configDirectory, repository, DateTimeOffset.Now,
                        requireThree && (preview == null || value.Slots.Count == 3));
                    if (preview != null && PcrClanGuide.Stamp(statePath) != expected) throw new IOException("三刀预设在推荐期间已变化，请重新读取。");
                    return (value, review, preview);
                }).ConfigureAwait(false);
                await Dispatcher.UIThread.InvokeAsync(() =>
                {
                    if (version != loadVersion) return;
                    if (result.preview != null)
                    {
                        recommend.IsEnabled = true;
                        candidate = result.review.Complete ? result.value : null;
                        saveCandidate.IsEnabled = candidate != null;
                        candidateSummary.Text = (candidate == null ? "" : PcrText.T("pcr.clan.daily.plan.view.complete_3") + Environment.NewLine) + result.preview.Details;
                        if (LoadTrial != null && result.preview.Trials.Count > 0)
                        {
                            var choices = new ComboBox { ItemsSource = result.preview.Trials, SelectedIndex = 0, MaxWidth = 560 };
                            Avalonia.Automation.AutomationProperties.SetName(choices, PcrText.T("pcr.clan.daily.plan.view.complete_4"));
                            var actions = new WrapPanel();
                            actions.Children.Add(choices);
                            actions.Children.Add(Button(PcrText.T("pcr.clan.daily.plan.view.complete_5"), () =>
                            {
                                if (choices.SelectedItem is PcrClanTrialChoice choice) _ = LoadTeamAsync(1, choice);
                            }));
                            trialActions.Content = actions;
                        }
                        status.Text = result.preview.Summary + (candidate == null ? "" : PcrText.T("pcr.clan.daily.plan.view.complete_6"));
                        return;
                    }
                    document = result.value; loadedHash = expected; loaded = true;
                    for (var index = 0; index < 3; index++) slots[index].Text = result.review.Slots[index];
                    warnings.Text = string.Join(Environment.NewLine, result.review.Warnings);
                    status.Text = requireThree ? ThreeReviewed : PcrText.T("pcr.clan.daily.plan.view.reload", document.Slots.Count);
                });
            }
            catch (Exception ex)
            {
                await Dispatcher.UIThread.InvokeAsync(() =>
                {
                    if (version != loadVersion) return;
                    if (readFile) loaded = false;
                    recommend.IsEnabled = true;
                    status.Text = guide == null ? PcrText.T("pcr.axis.view.load_saved_state_2", ex.Message) : PcrText.T("pcr.clan.daily.plan.view.complete_7", ex.Message);
                });
            }
            finally
            {
                loadGate.Release();
                if (cancellation != null)
                {
                    await Dispatcher.UIThread.InvokeAsync(() =>
                    {
                        if (previewCancellation == cancellation) previewCancellation = null;
                        cancellation.Dispose();
                    });
                }
            }
        }
    }
}
