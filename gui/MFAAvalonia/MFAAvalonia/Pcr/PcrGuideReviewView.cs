using System;
using System.Collections.Generic;
using System.Collections.ObjectModel;
using System.IO;
using System.Linq;
using System.Threading;
using System.Threading.Tasks;
using Avalonia;
using Avalonia.Controls;
using Avalonia.Data;
using Avalonia.Layout;
using Avalonia.Media;
using Avalonia.Media.Imaging;
using Avalonia.Markup.Xaml.Styling;
using Avalonia.Platform.Storage;

namespace MFAAvalonia.Pcr;

public sealed class PcrGuideReviewView : UserControl
{
    private readonly PcrGuideStore store;
    private readonly string accountDirectory;
    private readonly PcrGuideAccountStore accounts;
    private readonly PcrGuideLibrary library;
    private readonly ComboBox savedTeams = new() { MinWidth = 320, MaxWidth = 760, PlaceholderText = PcrText.T("pcr.guide.review.view.pcr_guide_review_view") };
    private readonly TextBlock teamSummary = new() { TextWrapping = TextWrapping.Wrap };
    private readonly Func<string?>? configuredAccount;
    private readonly Dictionary<string, TextBox> fields = new();
    private readonly CheckBox sourceConfirmed = new() { Content = PcrText.T("pcr.guide.review.view.pcr_guide_review_view_2") };
    private readonly CheckBox coverageConfirmed = new() { Content = PcrText.T("pcr.guide.review.view.pcr_guide_review_view_3") };
    private readonly TextBox report = new() { IsReadOnly = true, AcceptsReturn = true, TextWrapping = TextWrapping.Wrap, VerticalContentAlignment = VerticalAlignment.Top };
    private readonly TextBox minimum = new() { IsReadOnly = true, AcceptsReturn = true, TextWrapping = TextWrapping.Wrap, VerticalContentAlignment = VerticalAlignment.Top };
    private readonly TextBlock status = new() { TextWrapping = TextWrapping.Wrap };
    private readonly DataGrid conditions = new() { AutoGenerateColumns = false, MinHeight = 180, MaxHeight = 320, FontSize = 14 };
    private readonly DataGrid facts = new() { AutoGenerateColumns = false, MinHeight = 180, MaxHeight = 400, FontSize = 14 };
    private readonly TabControl tabs = new();
    private readonly Grid body = new();
    private readonly TextBlock heading = Note(PcrText.T("pcr.guide.review.view.pcr_guide_review_view_4"));
    private readonly TextBlock accountOverview = new() { TextWrapping = TextWrapping.Wrap };
    private readonly TextBlock loginOverview = new() { TextWrapping = TextWrapping.Wrap, FontWeight = FontWeight.SemiBold };
    private readonly Button manageAccount;
    private bool accountMismatch;
    private bool accountMissing;
    internal Func<string?>? AccountRefreshHint { get; set; }
    private bool accountExpired;
    private readonly StackPanel guideActions = new() { Spacing = 6 };
    private ScrollViewer accountScroll = null!;
    private TabItem accountTab = null!;
    private Button refreshAccount = null!;
    private Button stopAccount = null!;
    private Button acceptAccount = null!;
    private bool accountOnly;
    private readonly ComboBox rolePicker = new() { MinWidth = 260, MaxWidth = 480, PlaceholderText = PcrText.T("pcr.guide.review.view.pcr_guide_review_view_5") };
    private readonly TextBox roleSearch = new() { Watermark = PcrText.T("pcr.guide.review.view.pcr_guide_review_view_6") };
    private readonly TextBlock catalogStatus = new() { TextWrapping = TextWrapping.Wrap };
    private readonly TextBlock snapshotStatus = new() { TextWrapping = TextWrapping.Wrap };
    private readonly TextBox teamTable = new() { AcceptsReturn = true, MinHeight = 130, TextWrapping = TextWrapping.NoWrap,
        Watermark = PcrText.T("pcr.guide.review.view.pcr_guide_review_view_7") };
    private readonly CheckBox snapshotConfirmed = new() { Content = PcrText.T("pcr.guide.review.view.pcr_guide_review_view_8") };
    private PcrGuideCatalog? catalog;
    private PcrGuideSnapshot? snapshot;
    private PcrGuideIdentity? identity;
    private bool requiresImageReview;
    private readonly StackPanel identityPanel = new() { Spacing = 6 };
    private readonly StackPanel openingPanel = new() { Spacing = 8, Orientation = Orientation.Horizontal };
    private readonly CheckBox openingConfirmed = new() { Content = PcrText.T("pcr.guide.review.view.pcr_guide_review_view_9") };
    private Dictionary<int,bool?>? openingSets;
    private readonly List<Bitmap> identityImages = new();
    private ObservableCollection<PcrGuideCondition> conditionRows = new();
    private ObservableCollection<PcrGuideFact> factRows = new();
    private PcrGuideReport? currentReport;
    private bool loading;
    private bool dirty;
    private readonly Func<PcrGuideInput, CancellationToken, Task<byte[]>>? readSnapshot;
    private CancellationTokenSource? syncCancel;
    public bool HasCurrentReport => currentReport != null;
    public string ReportText => report.Text ?? "";
    public string MinimumText => minimum.Text ?? "";
    public string StatusText => status.Text ?? "";
    public event Action<PcrGuideSnapshot>? AccountAccepted;
    public event EventHandler? ManageAccountRequested;
    public void ShowAccountPage()
    {
        if (accountOnly) { RefreshConfiguredAccount(); return; }
        accountOnly = true;
        tabs.SelectedIndex = 1;
        accountTab.Content = null;
        body.Children.Clear(); body.Children.Add(accountScroll);
        guideActions.IsVisible = false;
        heading.Text = PcrText.T("pcr.guide.minimum.build_22");
        heading.FontSize = 22; heading.FontWeight = FontWeight.SemiBold;
        try { Display(Reuse(Capture()), currentReport); status.Text = ""; }
        catch (Exception ex) { RefreshConfiguredAccount(); status.Text = PcrText.T("pcr.guide.review.view.show_account_page", ex.Message); }
    }
    public void ShowGuidePage()
    {
        if (!accountOnly) return;
        accountOnly = false;
        body.Children.Clear(); accountTab.Content = accountScroll; body.Children.Add(tabs);
        guideActions.IsVisible = true;
        heading.Text = PcrText.T("pcr.guide.review.view.pcr_guide_review_view_4");
        heading.FontSize = FontSize; heading.FontWeight = FontWeight.Normal;
    }
    public string TeamSummaryText => teamSummary.Text ?? "";
    public IReadOnlyList<PcrGuideLibraryEntry> SavedTeams => library.Entries;

    private readonly string? refreshCatalogRepository;

    public PcrGuideReviewView(string path, Func<PcrGuideInput, CancellationToken, Task<byte[]>>? readSnapshot = null,
        Func<string?>? configuredAccount = null, string? refreshCatalogRepository = null)
    {
        store = new(path);
        accountDirectory = Path.GetDirectoryName(Path.GetFullPath(path))!;
        accounts = new(accountDirectory);
        library = new(Path.Combine(Path.GetDirectoryName(Path.GetFullPath(path))!, "guide-library"));
        this.configuredAccount = configuredAccount;
        this.readSnapshot = readSnapshot;
        this.refreshCatalogRepository = refreshCatalogRepository;
        DetachedFromVisualTree += (_, _) => syncCancel?.Cancel();
        Styles.Add(new StyleInclude(new Uri("avares://MFAAvalonia.Core/")) { Source = new Uri("avares://Avalonia.Controls.DataGrid/Themes/Fluent.xaml") });
        var guide = new StackPanel { Spacing = 8 };
        guide.Children.Add(Note(PcrText.T("pcr.guide.review.view.pcr_guide_review_view_10")));
        var importTools = new StackPanel { Spacing = 8 };
        Avalonia.Automation.AutomationProperties.SetName(savedTeams, PcrText.T("pcr.guide.review.view.pcr_guide_review_view_11"));
        guide.Children.Add(savedTeams);
        guide.Children.Add(Buttons(Button(PcrText.T("pcr.guide.review.view.pcr_guide_review_view_12"), () =>
        {
            if (savedTeams.SelectedItem is PcrGuideLibraryEntry entry) LoadSavedTeam(entry.Key);
            else status.Text = PcrText.T("pcr.guide.review.view.pcr_guide_review_view_13");
        })));
        importTools.Children.Add(Buttons(Button(PcrText.T("pcr.guide.review.view.pcr_guide_review_view_14"), PickDraft), Button(PcrText.T("pcr.guide.review.view.pcr_guide_review_view_15"), SaveDraft)));
        importTools.Children.Add(Buttons(Button(PcrText.T("pcr.guide.review.view.pcr_guide_review_view_16"), () => PickData(false))));
        importTools.Children.Add(catalogStatus);
        var batch = new StackPanel { Spacing = 6 };
        batch.Children.Add(Note(PcrText.T("pcr.guide.review.view.pcr_guide_review_view_17")));
        Avalonia.Automation.AutomationProperties.SetName(teamTable, PcrText.T("pcr.guide.review.view.pcr_guide_review_view_18"));
        batch.Children.Add(teamTable);
        batch.Children.Add(Button(PcrText.T("pcr.guide.review.view.pcr_guide_review_view_19"), () => ApplyTeamTable(teamTable.Text ?? "")));
        batch.Children.Add(Note(PcrText.T("pcr.guide.review.view.pcr_guide_review_view_20")));
        importTools.Children.Add(new Expander { Header = PcrText.T("pcr.guide.review.view.pcr_guide_review_view_21"), Content = batch });
        importTools.Children.Add(Buttons(Button(PcrText.T("pcr.guide.review.view.pcr_guide_review_view_24"), LoadIdentity), Button(PcrText.T("pcr.guide.review.view.pcr_guide_review_view_22"), PickIdentity), Button(PcrText.T("pcr.guide.review.view.pcr_guide_review_view_23"), ApplySourceTeam)));
        guide.Children.Add(identityPanel);
        guide.Children.Add(Note(PcrText.T("pcr.guide.review.view.pcr_guide_review_view_25")));
        guide.Children.Add(openingPanel);
        AddField(guide, "Title", PcrText.T("pcr.guide.review.view.pcr_guide_review_view_26"));
        AddPair(guide, "GuideServer", PcrText.T("pcr.guide.review.view.pcr_guide_review_view_28"), "GuideStage", PcrText.T("pcr.guide.review.view.pcr_guide_review_view_27"));
        guide.Children.Add(new Expander { Header = PcrText.T("pcr.guide.review.view.pcr_guide_review_view_29"), Content = importTools });
        var details = new StackPanel { Spacing = 8 };
        details.Children.Add(Note(PcrText.T("pcr.guide.review.view.pcr_guide_review_view_30")));
        details.Children.Add(openingConfirmed);
        AddField(details, "SourceUrl", PcrText.T("pcr.guide.review.view.pcr_guide_review_view_31"));
        details.Children.Add(Button(PcrText.T("pcr.guide.review.view.pcr_guide_review_view_32"), async () =>
        {
            var url = fields["SourceUrl"].Text;
            if (!PcrGuideReview.IsWebSource(url)) { status.Text = PcrText.T("pcr.guide.review.view.pcr_guide_review_view_33"); return; }
            var top = TopLevel.GetTopLevel(this);
            try { if (top != null) await top.Launcher.LaunchUriAsync(new Uri(url!)); }
            catch (Exception ex) { status.Text = PcrText.T("pcr.guide.review.view.pcr_guide_review_view_34", ex.Message); }
        }));
        AddPair(details, "RetrievedOn", PcrText.T("pcr.guide.review.view.pcr_guide_review_view_36"), "ValidThrough", PcrText.T("pcr.guide.review.view.pcr_guide_review_view_35"));
        AddPair(details, "GuideVersion", PcrText.T("pcr.guide.review.view.pcr_guide_review_view_38"), "Mode", PcrText.T("pcr.guide.review.view.pcr_guide_review_view_37"));
        AddField(details, "Material", PcrText.T("pcr.guide.review.view.pcr_guide_review_view_39"), multiline: true);
        details.Children.Add(sourceConfirmed);
        details.Children.Add(Buttons(Button(PcrText.T("pcr.guide.review.view.pcr_guide_review_view_40"), BindSelectedRole)));
        details.Children.Add(roleSearch); details.Children.Add(rolePicker);
        details.Children.Add(Note(PcrText.T("pcr.guide.review.view.pcr_guide_review_view_41")));
        details.Children.Add(Note(PcrText.T("pcr.guide.review.view.pcr_guide_review_view_42")));
        Columns(conditions, (PcrText.T("pcr.guide.review.view.pcr_guide_review_view_45"), "Character", 110), (PcrText.T("pcr.guide.review.view.pcr_guide_review_view_44"), "Form", 90), (PcrText.T("pcr.guide.review.view.pcr_guide_review_view_43"), "Field", 100),
            (PcrText.T("pcr.guide.review.view.pcr_guide_review_view_47"), "Comparison", 65), (PcrText.T("pcr.guide.review.view.pcr_guide_review_view_48"), "Expected", 100), (PcrText.T("pcr.guide.review.view.pcr_guide_review_view_46"), "Evidence", 240));
        details.Children.Add(conditions);
        details.Children.Add(Buttons(Button(PcrText.T("pcr.guide.review.view.pcr_guide_review_view_49"), () => { conditionRows.Add(new()); Invalidate(); }),
            Button(PcrText.T("pcr.guide.review.view.pcr_guide_review_view_50"), () => { if (conditions.SelectedItem is PcrGuideCondition c) { conditionRows.Remove(c); Invalidate(); } })));
        details.Children.Add(coverageConfirmed);
        details.Children.Add(Buttons(Button(PcrText.T("pcr.guide.review.view.pcr_guide_review_view_51"), () => LoadExample()), Button(PcrText.T("pcr.guide.review.view.pcr_guide_review_view_52"), () => LoadExample(true))));
        guide.Children.Add(new Expander { Header = PcrText.T("pcr.guide.review.view.pcr_guide_review_view_53"), Content = details });

        var account = new StackPanel { Spacing = 12 };
        account.Children.Add(loginOverview);
        account.Children.Add(accountOverview);
        manageAccount = Button(PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_30"), () => ManageAccountRequested?.Invoke(this, EventArgs.Empty));
        manageAccount.Name = "GuideManageAccount";
        refreshAccount = Button(PcrText.T("pcr.guide.review.view.pcr_guide_review_view_54"), ReadSnapshot);
        stopAccount = Button(PcrText.T("pcr.guide.review.view.pcr_guide_review_view_55"), () => syncCancel?.Cancel()); stopAccount.IsVisible = false;
        acceptAccount = Button(PcrText.T("pcr.guide.review.view.pcr_guide_review_view_56"), UseAccountAndReturn);
        account.Children.Add(Buttons(manageAccount, refreshAccount, acceptAccount, stopAccount));
        account.Children.Add(Note(PcrText.T("pcr.guide.review.view.pcr_guide_review_view_57")));
        var accountDetails = new StackPanel { Spacing = 8 };
        accountDetails.Children.Add(Buttons(Button(PcrText.T("pcr.guide.review.view.pcr_guide_review_view_58"), () => PickData(true)), Button(PcrText.T("pcr.guide.review.view.pcr_guide_review_view_59"), ClearAccount),
            Button(PcrText.T("pcr.guide.review.view.pcr_guide_review_view_60"), ReuseAccount)));
        accountDetails.Children.Add(snapshotStatus); accountDetails.Children.Add(snapshotConfirmed);
        accountDetails.Children.Add(teamSummary);
        accountDetails.Children.Add(Note(PcrText.T("pcr.guide.review.view.pcr_guide_review_view_61")));
        AddPair(accountDetails, "TargetServer", PcrText.T("pcr.guide.review.view.pcr_guide_review_view_63"), "TargetStage", PcrText.T("pcr.guide.review.view.pcr_guide_review_view_62"));
        AddField(accountDetails, "TargetVersion", PcrText.T("pcr.guide.review.view.pcr_guide_review_view_64"));
        AddPair(accountDetails, "AccountLabel", PcrText.T("pcr.guide.review.view.pcr_guide_review_view_66"), "AccountObservedOn", PcrText.T("pcr.guide.review.view.pcr_guide_review_view_65"));
        AddPair(accountDetails, "AccountServer", PcrText.T("pcr.guide.review.view.pcr_guide_review_view_67"), "AccountVersion", PcrText.T("pcr.guide.review.view.pcr_guide_review_view_68"));
        accountDetails.Children.Add(Note(PcrText.T("pcr.guide.review.view.pcr_guide_review_view_69")));
        Columns(facts, (PcrText.T("pcr.guide.review.view.pcr_guide_review_view_45"), "Character", 110), (PcrText.T("pcr.guide.review.view.pcr_guide_review_view_44"), "Form", 90), (PcrText.T("pcr.guide.review.view.pcr_guide_review_view_43"), "Field", 100),
            (PcrText.T("pcr.guide.review.view.pcr_guide_review_view_70"), "Value", 85), (PcrText.T("pcr.guide.review.view.pcr_guide_review_view_71"), "Source", 230));
        facts.Columns.Add(new DataGridCheckBoxColumn { Header = PcrText.T("pcr.guide.review.view.pcr_guide_review_view_72"), Binding = new Binding("Confirmed") { Mode = BindingMode.TwoWay } });
        accountDetails.Children.Add(facts);
        accountDetails.Children.Add(Buttons(Button(PcrText.T("pcr.guide.review.view.pcr_guide_review_view_73"), AddFactsFromConditions),
            Button(PcrText.T("pcr.guide.review.view.pcr_guide_review_view_74"), () => { factRows.Add(new()); Invalidate(); }),
            Button(PcrText.T("pcr.guide.review.view.pcr_guide_review_view_75"), () => { if (facts.SelectedItem is PcrGuideFact f) { factRows.Remove(f); Invalidate(); } })));
        accountDetails.Children.Add(Note(PcrText.T("pcr.guide.review.view.pcr_guide_review_view_76")));
        account.Children.Add(new Expander { Header = PcrText.T("pcr.guide.review.view.pcr_guide_review_view_77"), Content = accountDetails });

        accountScroll = Scroll(account);
        accountTab = new TabItem { Header = PcrText.T("pcr.guide.review.view.pcr_guide_review_view_78"), Content = accountScroll };
        tabs.ItemsSource = new[] {
            new TabItem { Header = PcrText.T("pcr.guide.review.view.pcr_guide_review_view_79"), Content = Scroll(guide) },
            accountTab,
            new TabItem { Header = PcrText.T("pcr.guide.review.view.pcr_guide_review_view_80"), Content = report },
            new TabItem { Header = PcrText.T("pcr.guide.review.view.pcr_guide_review_view_81"), Content = minimum }
        };
        var footer = new StackPanel { Spacing = 6 };
        guideActions.Children.Add(Buttons(Button(PcrText.T("pcr.guide.review.view.pcr_guide_review_view_82"), ConfirmTeamAndSave),
            Button(PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_73"), Save), Button(PcrText.T("pcr.guide.review.view.pcr_guide_review_view_83"), Check), Button(PcrText.T("pcr.clan.guide.view.pcr_clan_guide_view_72"), Reload)));
        footer.Children.Add(guideActions); footer.Children.Add(status);
        var layout = new Grid { RowDefinitions = new RowDefinitions("Auto,*,Auto"), Margin = new Thickness(16), RowSpacing = 10 };
        layout.Children.Add(heading);
        body.Children.Add(tabs); Grid.SetRow(body, 1); layout.Children.Add(body);
        Grid.SetRow(footer, 2); layout.Children.Add(footer);
        Content = layout;
        conditions.CellEditEnded += (_, e) =>
        {
            if (e.Column.DisplayIndex is 0 or 1 && e.Row.DataContext is PcrGuideCondition c) c.UnitId = null;
            coverageConfirmed.IsChecked = false; Invalidate();
            ResetOpening();
        };
        facts.CellEditEnded += (_, e) =>
        {
            if (e.Column is not DataGridCheckBoxColumn && e.Row.DataContext is PcrGuideFact fact)
            { fact.Confirmed = false; if (e.Column.DisplayIndex is 0 or 1) fact.UnitId = null; }
            Invalidate();
        };
        sourceConfirmed.IsCheckedChanged += (_, _) => Invalidate();
        coverageConfirmed.IsCheckedChanged += (_, _) => Invalidate();
        snapshotConfirmed.IsCheckedChanged += (_, _) => Invalidate();
        openingConfirmed.IsCheckedChanged += (_, _) => Invalidate();
        roleSearch.PropertyChanged += (_, e) => { if (e.Property == TextBox.TextProperty) FilterRoles(); };
        Avalonia.Automation.AutomationProperties.SetName(roleSearch, PcrText.T("pcr.guide.review.view.pcr_guide_review_view_84"));
        Avalonia.Automation.AutomationProperties.SetName(rolePicker, PcrText.T("pcr.guide.review.view.pcr_guide_review_view_85"));
        Reload();
    }

    private static TextBlock Note(string text) => new() { Text = text, TextWrapping = TextWrapping.Wrap };
    private static ScrollViewer Scroll(Control content) => new() { Content = content, HorizontalScrollBarVisibility = Avalonia.Controls.Primitives.ScrollBarVisibility.Disabled };
    private static WrapPanel Buttons(params Button[] buttons)
    {
        var panel = new WrapPanel();
        foreach (var button in buttons) { button.Margin = new Thickness(0, 0, 8, 4); panel.Children.Add(button); }
        return panel;
    }
    private Button Button(string text, Action action)
    {
        var button = new Button { Content = text };
        button.Click += (_, _) => { try { action(); } catch (Exception ex) { status.Text = PcrText.T("pcr.guide.review.view.button", ex.Message); } };
        return button;
    }
    private void AddPair(StackPanel parent, string key1, string label1, string key2, string label2)
    {
        var grid = new Grid { ColumnDefinitions = new ColumnDefinitions("*,*"), ColumnSpacing = 12 };
        var left = new StackPanel(); var right = new StackPanel();
        AddField(left, key1, label1); AddField(right, key2, label2);
        grid.Children.Add(left); Grid.SetColumn(right, 1); grid.Children.Add(right); parent.Children.Add(grid);
    }
    private void AddField(StackPanel parent, string key, string label, bool multiline = false)
    {
        parent.Children.Add(Note(label));
        var box = new TextBox { AcceptsReturn = multiline, MinHeight = multiline ? 130 : 32, TextWrapping = TextWrapping.Wrap,
            VerticalContentAlignment = multiline ? VerticalAlignment.Top : VerticalAlignment.Center };
        Avalonia.Automation.AutomationProperties.SetName(box, label);
        fields.Add(key, box);
        box.PropertyChanged += (_, e) =>
        {
            if (e.Property != TextBox.TextProperty) return;
            if (!loading)
            {
                if (key is "SourceUrl" or "Material" or "GuideServer" or "GuideStage" or "GuideVersion" or "Mode" or "RetrievedOn")
                    sourceConfirmed.IsChecked = false;
                if (key == "Material") coverageConfirmed.IsChecked = false;
                if (key is "SourceUrl" or "Material" or "GuideServer" or "GuideStage")
                { identity = null; openingConfirmed.IsChecked = false; ShowIdentity(); }
                if (key is "AccountLabel" or "AccountServer" or "AccountVersion" or "AccountObservedOn" or "TargetServer" or "TargetVersion")
                    snapshotConfirmed.IsChecked = false;
            }
            Invalidate();
        };
        parent.Children.Add(box);
    }
    private static void Columns(DataGrid grid, params (string Label, string Property, int Width)[] columns)
    {
        foreach (var c in columns) grid.Columns.Add(new DataGridTextColumn { Header = c.Label, FontSize = 14,
            Binding = new Binding(c.Property) { Mode = BindingMode.TwoWay }, Width = new DataGridLength(c.Width) });
    }
    private void Commit()
    {
        conditions.CommitEdit(DataGridEditingUnit.Row, true);
        facts.CommitEdit(DataGridEditingUnit.Row, true);
    }
    private void Invalidate()
    {
        if (loading) return;
        currentReport = null; dirty = true;
        ShowIdentity();
        ShowTeamSummary();
        report.Text = PcrText.T("pcr.guide.review.view.invalidate");
        minimum.Text = PcrText.T("pcr.guide.review.view.invalidate_2");
        status.Text = PcrText.T("pcr.guide.review.view.invalidate_3");
    }
    public PcrGuideInput Capture()
    {
        Commit();
        var input = new PcrGuideInput { SourceConfirmed = sourceConfirmed.IsChecked == true,
            CoverageConfirmed = coverageConfirmed.IsChecked == true,
            Catalog = catalog, Snapshot = snapshot, SnapshotConfirmed = snapshotConfirmed.IsChecked == true, Identity = identity,
            RequiresImageReview = requiresImageReview,
            OpeningSets=openingSets, OpeningConfirmed=openingConfirmed.IsChecked==true,
            Conditions = conditionRows.ToList(), Facts = factRows.ToList() };
        foreach (var (key, box) in fields) typeof(PcrGuideInput).GetProperty(key)!.SetValue(input, box.Text ?? "");
        return input;
    }
    public void Display(PcrGuideInput input, PcrGuideReport? savedReport = null)
    {
        loading = true;
        try
        {
            foreach (var (key, box) in fields) box.Text = (string?)typeof(PcrGuideInput).GetProperty(key)!.GetValue(input) ?? "";
            sourceConfirmed.IsChecked = input.SourceConfirmed; coverageConfirmed.IsChecked = input.CoverageConfirmed;
            catalog = input.Catalog; snapshot = input.Snapshot; snapshotConfirmed.IsChecked = input.SnapshotConfirmed;
            identity = input.Identity;
            requiresImageReview = input.RequiresImageReview || identity?.ImportedSource != null;
            openingSets=input.OpeningSets == null ? null : new(input.OpeningSets); openingConfirmed.IsChecked=input.OpeningConfirmed;
            catalogStatus.Text = catalog == null ? PcrText.T("pcr.guide.review.view.display") : PcrText.T("pcr.guide.review.view.display_2", catalog.Units.Count, catalog.ContentVersion);
            snapshotStatus.Text = accounts.Describe(input, DateTimeOffset.Now);
            ShowAccountSummary(input);
            FilterRoles();
            conditionRows = new(input.Conditions); factRows = new(input.Facts);
            ShowIdentity();
            ShowOpening();
            ShowTeamSummary();
            conditions.ItemsSource = conditionRows; facts.ItemsSource = factRows;
            currentReport = savedReport?.InputHash == PcrGuideReview.Fingerprint(input) ? savedReport : null;
            var displayReport = currentReport == null ? null : PcrGuideReview.CheckDisplay(input, currentReport.CheckedAt);
            report.Text = displayReport?.Text ?? PcrText.T("pcr.guide.review.view.display_3");
            minimum.Text = displayReport == null ? PcrText.T("pcr.guide.review.view.display_4")
                : PcrGuideMinimum.CheckDisplay(input, displayReport, DateTimeOffset.Now, configuredAccount?.Invoke()).Text;
            dirty = false;
        }
        finally { loading = false; }
    }
    public void Check()
    {
        var input = Capture(); var now = DateTimeOffset.Now;
        currentReport = PcrGuideReview.Check(input, now);
        var displayReport = PcrGuideReview.CheckDisplay(input, now);
        minimum.Text = PcrGuideMinimum.CheckDisplay(input, displayReport, now, configuredAccount?.Invoke()).Text;
        ShowIdentity();
        report.Text = displayReport.Text; tabs.SelectedIndex = 2; dirty = true;
        status.Text = PcrText.T("pcr.guide.review.view.check");
    }
    public void Save()
    {
        var input = Capture();
        store.Save(new() { Input = input, Report = currentReport });
        dirty = false; status.Text = PcrText.T("pcr.guide.review.view.save");
        try
        {
            if (library.Save(input))
            {
                savedTeams.ItemsSource = library.Entries;
                status.Text += PcrText.T("pcr.guide.review.view.save_2");
            }
        }
        catch (Exception ex) { status.Text += PcrText.T("pcr.guide.review.view.save_3", ex.Message); }
    }
    public void ConfirmTeamAndSave()
    {
        // Work on a copy so a rejected confirmation cannot alter the current evidence.
        var input = PcrGuideReview.Parse(PcrGuideReview.Serialize(new PcrGuideDocument { Input = Capture() })).Input;
        var accountId = configuredAccount?.Invoke();
        if (string.IsNullOrEmpty(accountId)) throw new InvalidOperationException("请先在原账号配置中选择账号。");
        input = accounts.Reuse(input, accountId, DateTimeOffset.Now);
        if (input.Catalog == null || input.Snapshot?.AccountId != accountId
            || accounts.Stamp(input.Catalog, accountId) != input.Snapshot.Sha256)
            throw new InvalidOperationException("缺少当前账号的本机快照；请在账号页复用或读取资料。");
        input.SnapshotConfirmed = true;
        if (input.Identity?.Reviewable() != true) throw new InvalidOperationException("请先载入这份作业的原图并对上五人。");
        if (input.Identity.Members.Any(m => !File.Exists(Path.Combine(PcrAlphaOwner.Repository, "assets", "character-pack", "icons", "characters", $"icon_unit_{m.IconUnitId}.png"))))
            throw new InvalidOperationException("角色目录头像缺失，暂不能确认五人。");
        var ids = input.Identity.Members.Select(m => m.UnitId).Order().ToArray();
        input.OpeningSets ??= PcrGuideTrial.SuggestedSets(input);
        if (input.OpeningSets == null || !input.OpeningSets.Keys.Order().SequenceEqual(ids) || input.OpeningSets.Values.Any(v => !v.HasValue))
            throw new InvalidOperationException("请明确五人的 SET 开关；AUTO 保持开启。");
        for (var index = 0; index < input.Identity.Members.Count; index++)
            if (input.Identity.NeedsConfirmation(input.Identity.Members[index])) input.Identity.Confirm(index, input);
        if (!input.Identity.Matches(input)) throw new InvalidOperationException("原图、目标关卡与五人编号未对应，请核对后保存。");
        input.OpeningConfirmed = true;
        var checkedReport = PcrGuideReview.Check(input, DateTimeOffset.Now);
        if (!checkedReport.Summary.StartsWith("可以试打") && !checkedReport.Summary.StartsWith("离线对照已完成"))
            throw new InvalidOperationException(checkedReport.Summary + " 请查看详细对照中的账号、五人与开场状态。");
        if (input.Identity.Executable()) _ = PcrGuideTrial.CreatePlan(input);
        Display(input, checkedReport); dirty = true; Save();
        status.Text = PcrText.T("pcr.guide.review.view.confirm_team_and_save")
            + PcrGuideReview.CheckDisplay(input, checkedReport.CheckedAt).Summary;
    }
    public void Reload()
    {
        try
        {
            var doc = store.Load(); Display(doc.Input, doc.Report);
            library.Reload(); savedTeams.ItemsSource = library.Entries; savedTeams.SelectedIndex = -1;
            status.Text = PcrText.T("pcr.guide.review.view.reload");
        }
        catch (Exception ex) { currentReport = null; report.Text = PcrText.T("pcr.guide.review.view.reload_2"); status.Text = PcrText.T("pcr.guide.review.view.reload_3", ex.Message); }
    }
    public void LoadExample(bool textExample = false)
    {
        if (dirty) { status.Text = PcrText.T("pcr.guide.review.view.load_example"); return; }
        Display(textExample ? PcrGuideReview.TextExample() : PcrGuideReview.RealExample()); Invalidate(); tabs.SelectedIndex = 0;
        status.Text = textExample ? PcrText.T("pcr.guide.review.view.load_example_2") :
            PcrText.T("pcr.guide.review.view.load_example_3");
    }
    public void AddFactsFromConditions()
    {
        Commit();
        foreach (var c in conditionRows)
            if (!factRows.Any(f => f.Character == c.Character && f.Form == c.Form && f.Field == c.Field))
                factRows.Add(new() { UnitId = c.UnitId, Character = c.Character, Form = c.Form, Field = c.Field });
        Invalidate();
    }
    private void FilterRoles()
    {
        var query = roleSearch.Text?.Trim() ?? "";
        rolePicker.ItemsSource = catalog?.Units.Where(u => u.Name.Contains(query, StringComparison.OrdinalIgnoreCase)
            || u.UnitId.ToString().Contains(query, StringComparison.Ordinal)).Take(80).ToList();
        rolePicker.SelectedItem = null;
    }
    public void BindSelectedRole()
    {
        Commit();
        if (conditions.SelectedItem is not PcrGuideCondition condition || rolePicker.SelectedItem is not PcrGuideUnit unit)
        { status.Text = PcrText.T("pcr.guide.review.view.bind_selected_role"); return; }
        PcrGuideData.Bind(condition, unit);
        conditions.ItemsSource = null; conditions.ItemsSource = conditionRows; conditions.SelectedItem = condition;
        coverageConfirmed.IsChecked = false; Invalidate();
    }
    public void ImportCatalog(byte[] bytes, string fileName)
    {
        var imported = PcrGuideData.Catalog(bytes, fileName);
        var input = Capture(); input.Catalog = imported; input.SnapshotConfirmed = false;
        PcrGuideReview.Validate(input); Display(input); Invalidate();
        status.Text = PcrText.T("pcr.guide.review.view.import_catalog", imported.Units.Count);
    }
    public void ImportSnapshot(byte[] bytes, string fileName)
    {
        var current = Capture();
        var id = current.Snapshot?.AccountId ?? configuredAccount?.Invoke() ?? Newtonsoft.Json.Linq.JObject.Parse(System.Text.Encoding.UTF8.GetString(bytes))["account_id"]?.ToString() ?? "";
        PublishSnapshot(current, bytes, fileName, id, current.Catalog == null ? null : accounts.Stamp(current.Catalog, id));
    }
    private void PublishSnapshot(PcrGuideInput current, byte[] bytes, string fileName, string accountId, string? expectedHash)
    {
        var now = DateTimeOffset.Now;
        var catalog = current.Catalog ?? throw new InvalidDataException("请先导入静态角色表。");
        _ = PcrGuideData.AccountSnapshot(bytes, catalog, accountId, now);
        var input = PcrGuideData.Import(current, bytes, fileName, now);
        accounts.Save(bytes, catalog, accountId, now, expectedHash);
        Display(input); Invalidate();
        status.Text = PcrText.T("pcr.guide.review.view.publish_snapshot");
    }
    private void ShowAccountSummary(PcrGuideInput input)
    {
        accountExpired = false;
        if (input.Snapshot is not { } saved)
            accountOverview.Text = PcrText.T("pcr.guide.review.view.show_account_summary");
        else
        {
            var count = PcrText.T("pcr.guide.review.view.show_account_summary_2");
            try
            {
                if (input.Catalog != null && accounts.Stamp(input.Catalog, saved.AccountId) == saved.Sha256)
                {
                    var path = PcrClanGuide.SnapshotPaths(accountDirectory).Single(p =>
                        PcrClanGuide.Hash(PcrGuideData.ReadLocal(p)).Equals(saved.Sha256, StringComparison.OrdinalIgnoreCase));
                    var data = PcrGuideData.AccountSnapshot(PcrGuideData.ReadLocal(path), input.Catalog, saved.AccountId, DateTimeOffset.Now);
                    count = PcrText.T("pcr.guide.review.view.show_account_summary_3", data["units"]!.Count());
                }
            }
            catch (Exception) { /* The detailed status retains the reason an unmatched cache cannot be reused. */ }
            var observed = PcrGuideData.Observation(saved.ObservedAt);
            accountExpired = DateTimeOffset.Now - observed > TimeSpan.FromHours(24);
            accountOverview.Text = PcrText.T("pcr.guide.review.view.show_account_summary_4", saved.AccountId, count,
                    observed.ToOffset(TimeSpan.FromHours(8)).ToString("yyyy-MM-dd HH:mm"), saved.ContentVersion)
                + (accountExpired ? PcrText.T("pcr.guide.review.view.show_account_summary_5") : "");
        }
        RefreshConfiguredAccount();
    }
    // Account management is shared with Labyrinth. Returning from it must not log in,
    // replace the snapshot, clear hand-entered facts or confirm the current team.
    public void RefreshConfiguredAccount()
    {
        string? id = null;
        string? hint = null;
        try { id = configuredAccount?.Invoke(); hint = AccountRefreshHint?.Invoke(); }
        catch (Exception ex) { status.Text = PcrText.T("pcr.guide.review.view.refresh_configured_account", ex.Message); }
        accountMissing = hint != null || string.IsNullOrWhiteSpace(id);
        accountMismatch = !string.IsNullOrWhiteSpace(id) && snapshot != null && snapshot.AccountId != id;
        loginOverview.Text = accountMissing
            ? hint ?? PcrText.T("pcr.guide.review.view.refresh_configured_account_2")
            : PcrText.T("pcr.guide.review.view.refresh_configured_account_3", id);
        if (accountMismatch)
            loginOverview.Text += PcrText.T("pcr.guide.review.view.refresh_configured_account_4", snapshot!.AccountId);
        SetAccountBusy();
    }
    private void SetAccountBusy()
    {
        manageAccount.IsEnabled = syncCancel == null;
        refreshAccount.IsEnabled = syncCancel == null && !accountMismatch && (!accountMissing || configuredAccount == null);
        stopAccount.IsVisible = syncCancel != null;
        acceptAccount.IsEnabled = syncCancel == null && snapshot != null && !accountExpired && !accountMismatch;
    }
    public void UseAccountAndReturn()
    {
        if (syncCancel != null) throw new InvalidOperationException("请等待刷新结束，或先停止读取。");
        var input = Reuse(Capture());
        var saved = input.Snapshot ?? throw new InvalidOperationException("尚无账号资料，请先刷新。");
        if (input.Catalog == null || accounts.Stamp(input.Catalog, saved.AccountId) != saved.Sha256
            || DateTimeOffset.Now - PcrGuideData.Observation(saved.ObservedAt) > TimeSpan.FromHours(24))
            throw new InvalidOperationException("账号缓存无效或已过期，请先刷新。");
        Display(input, currentReport);
        // Retain the versioned catalog in its existing document; this does not confirm a guide or team.
        store.Save(new() { Input = input, Report = currentReport });
        dirty = false; status.Text = PcrText.T("pcr.guide.review.view.use_account_and_return");
        AccountAccepted?.Invoke(saved);
    }
    private PcrGuideInput Reuse(PcrGuideInput input) => accounts.Reuse(input, configuredAccount?.Invoke() ?? input.Snapshot?.AccountId, DateTimeOffset.Now);
    public void ReuseAccount()
    {
        Display(Reuse(Capture())); Invalidate();
        status.Text = PcrText.T("pcr.guide.review.view.reuse_account");
    }
    public void ApplyTeamTable(string text)
    {
        var input = Reuse(PcrGuideDraft.ApplyTable(Capture(),text));
        Display(input); Invalidate(); tabs.SelectedIndex = 0;
        status.Text = PcrText.T("pcr.guide.review.view.apply_team_table", input.Facts.Count);
    }
    public void ImportDraft(byte[] bytes)
    {
        if (dirty) { status.Text = PcrText.T("pcr.guide.review.view.import_draft"); return; }
        var input = Reuse(PcrGuideDraft.Import(Capture(),bytes));
        Display(input); Invalidate(); tabs.SelectedIndex = 0;
        status.Text = PcrText.T("pcr.guide.review.view.import_draft_2", input.Facts.Count);
    }
    public string ExportDraft() => PcrGuideDraft.Export(Capture());
    public void LoadSavedTeam(string key)
    {
        if (dirty) { status.Text = PcrText.T("pcr.guide.review.view.load_saved_team"); return; }
        ImportDraft(library.Read(key));
    }
    private void ShowTeamSummary()
    {
        var members = conditionRows.Where(c => c.Field == "持有" && c.UnitId.HasValue).ToList();
        if (members.Count != 5) { teamSummary.Text = PcrText.T("pcr.guide.review.view.show_team_summary"); return; }
        string Actual(int? id, string field)
        {
            var values = factRows.Where(f => f.UnitId == id && f.Field == field && f.Confirmed && !string.IsNullOrWhiteSpace(f.Value)).ToList();
            return values.Count == 1 ? values[0].Value : PcrText.T("pcr.character.data.owner.run_async_9");
        }
        var sets = openingSets ?? PcrGuideTrial.SuggestedSets(new() { Conditions = conditionRows.ToList() });
        teamSummary.Text = PcrText.T("pcr.guide.review.view.show_team_summary_2", fields["GuideStage"].Text) + "\n" + string.Join("\n", members.Select(c =>
        {
            var set = sets?.GetValueOrDefault(c.UnitId!.Value);
            var state = set == true ? PcrText.T("pcr.axis.view.apply_auto_button_2") : set == false ? PcrText.T("pcr.axis.view.apply_auto_button") : PcrText.T("pcr.clan.guide.view.update_simulation_9");
            return PcrText.T("pcr.guide.review.view.show_team_summary_3", c.Character, c.UnitId,
                Actual(c.UnitId, "持有"), Actual(c.UnitId, "等级"), Actual(c.UnitId, "Rank"), state);
        })) + PcrText.T("pcr.guide.review.view.show_team_summary_4", snapshot?.ObservedAt ?? PcrText.T("pcr.guide.review.view.show_team_summary_5"));
    }
    private async void PickDraft()
    {
        try
        {
            if (dirty) { status.Text = PcrText.T("pcr.guide.review.view.import_draft"); return; }
            var storage = TopLevel.GetTopLevel(this)?.StorageProvider ?? throw new InvalidOperationException("本机文件选择器不可用。");
            var files = await storage.OpenFilePickerAsync(new FilePickerOpenOptions { Title=PcrText.T("pcr.guide.review.view.pcr_guide_review_view_14"),AllowMultiple=false,
                FileTypeFilter=[new FilePickerFileType(PcrText.T("pcr.guide.review.view.pick_draft")) { Patterns=["*.json"] }] });
            if (files.Count == 1) ImportDraft(PcrGuideData.ReadLocal(files[0].TryGetLocalPath() ?? throw new InvalidDataException("请选择本机文件。")));
        }
        catch (Exception e) { status.Text=PcrText.T("pcr.guide.review.view.pick_draft_2", e.Message); }
    }
    private async void SaveDraft()
    {
        try
        {
            var json = ExportDraft();
            var storage = TopLevel.GetTopLevel(this)?.StorageProvider ?? throw new InvalidOperationException("本机文件选择器不可用。");
            var file = await storage.SaveFilePickerAsync(new FilePickerSaveOptions { Title=PcrText.T("pcr.guide.review.view.save_draft"),
                SuggestedFileName="攻略草稿.guide.json",DefaultExtension="json" });
            if (file == null) return;
            var path = file.TryGetLocalPath() ?? throw new InvalidDataException("请选择本机文件。");
            if (!Path.IsPathFullyQualified(path) || path.StartsWith(@"\\") || path.StartsWith("//")) throw new InvalidDataException("请选择本机文件。");
            using var stream = new FileStream(path,FileMode.CreateNew,FileAccess.Write,FileShare.None);
            using var writer = new StreamWriter(stream,new System.Text.UTF8Encoding(false));
            writer.Write(json);
            status.Text=PcrText.T("pcr.guide.review.view.save_draft_2");
        }
        catch (IOException) { status.Text=PcrText.T("pcr.guide.review.view.save_draft_3"); }
        catch (Exception e) { status.Text=PcrText.T("pcr.guide.review.view.save_draft_4", e.Message); }
    }
    public void LoadIdentity()
    {
        var input = Capture();
        if (input.SourceUrl != PcrGuideIdentity.Url || !PcrGuideIdentity.Supports(input.GuideStage) || input.GuideServer != "国服 B 站")
        { status.Text = PcrText.T("pcr.guide.review.view.load_identity"); return; }
        identity = PcrGuideIdentity.Load(PcrAlphaOwner.Repository, input.GuideStage);
        ShowIdentity(); Invalidate();
        status.Text = PcrText.T("pcr.guide.review.view.load_identity_2");
    }
    public void ImportIdentity(byte[] bytes)
    {
        var imported = PcrGuideIdentity.Import(bytes,Capture());
        using (var stream = new MemoryStream(Convert.FromBase64String(imported.ImageBase64)))
        using (var image = new Bitmap(stream))
            if (image.PixelSize.Width != 344 || image.PixelSize.Height != 66) throw new InvalidDataException("原图尺寸不符合已校准布局。");
        identity = imported; requiresImageReview = true; sourceConfirmed.IsChecked = false;
        openingConfirmed.IsChecked = false; Invalidate();
        status.Text = PcrText.T("pcr.guide.review.view.import_identity");
    }
    private async void PickIdentity()
    {
        try
        {
            var storage = TopLevel.GetTopLevel(this)?.StorageProvider ?? throw new InvalidOperationException("本机文件选择器不可用。");
            var files = await storage.OpenFilePickerAsync(new FilePickerOpenOptions { Title=PcrText.T("pcr.guide.review.view.pcr_guide_review_view_22"), AllowMultiple=false,
                FileTypeFilter=[new FilePickerFileType(PcrText.T("pcr.guide.review.view.pick_identity")) { Patterns=["*.json"] }] });
            if (files.Count == 1) ImportIdentity(PcrGuideData.ReadLocal(files[0].TryGetLocalPath() ?? throw new InvalidDataException("请选择本机文件。")));
        }
        catch (Exception e) { status.Text=PcrText.T("pcr.guide.review.view.pick_identity_2", e.Message); }
    }
    public void ApplySourceTeam()
    {
        if (identity == null) { status.Text=PcrText.T("pcr.guide.review.view.apply_source_team"); return; }
        var input=Reuse(PcrGuideDraft.FromSource(Capture(),identity));
        Display(input); Invalidate(); tabs.SelectedIndex=0;
        status.Text=PcrText.T("pcr.guide.review.view.apply_source_team_2");
    }
    private void ShowIdentity()
    {
        identityPanel.Children.Clear();
        foreach (var bitmap in identityImages) bitmap.Dispose();
        identityImages.Clear();
        if (identity?.Reviewable() != true)
        { identityPanel.Children.Add(Note(PcrText.T("pcr.guide.review.view.show_identity"))); return; }
        using var stream = new MemoryStream(Convert.FromBase64String(identity.ImageBase64));
        var original = new Bitmap(stream); identityImages.Add(original);
        identityPanel.Children.Add(Note(PcrText.T("pcr.guide.review.view.show_identity_2")));
        if (identity.ImportedSource is {} evidence)
            identityPanel.Children.Add(Note(PcrText.T("pcr.guide.review.view.show_identity_3", identity.SourceUrl, evidence.Locator, evidence.RetrievedOn, evidence.OriginalSha256,
                identity.Executable() ? PcrText.T("pcr.guide.review.view.show_identity_4") : PcrText.T("pcr.guide.review.view.show_identity_5"))));
        identityPanel.Children.Add(new Image { Source = original, Width = 556.5, Height = 99, HorizontalAlignment = HorizontalAlignment.Left });
        var rows = new WrapPanel();
        for (var index = 0; index < identity.Members.Count; index++)
        {
            var member = identity.Members[index];
            var cell = new StackPanel { Width = 168, Margin = new Thickness(0, 0, 8, 8), Spacing = 4 };
            var pair = new StackPanel { Orientation = Orientation.Horizontal, Spacing = 4 };
            pair.Children.Add(new Border { Width = 60, Height = 60, Background = new ImageBrush(original)
                { SourceRect = new RelativeRect(50 + index * 50, 3, 50, 50, RelativeUnit.Absolute), Stretch = Stretch.Fill } });
            pair.Children.Add(Note("→"));
            var iconPath = Path.Combine(PcrAlphaOwner.Repository, "assets", "character-pack", "icons", "characters", $"icon_unit_{member.IconUnitId}.png");
            if (File.Exists(iconPath))
            {
                var icon = new Bitmap(iconPath); identityImages.Add(icon);
                pair.Children.Add(new Image { Source = icon, Width = 60, Height = 60 });
            }
            else pair.Children.Add(Note(PcrText.T("pcr.guide.review.view.show_identity_6")));
            cell.Children.Add(pair);
            var name = catalog?.Units.FirstOrDefault(u => u.UnitId == member.UnitId)?.Name ?? member.Name;
            cell.Children.Add(Note(PcrText.T("pcr.guide.review.view.show_identity_7", name, member.UnitId)));
            if (identity.NeedsConfirmation(member))
            {
                var confirmationText = member.ConfirmedFor == identity.ConfirmationBinding(member, PcrGuideIdentity.MaterialHash(new() { Material=fields["Material"].Text ?? "" }))
                    ? PcrText.T("pcr.guide.review.view.show_identity_8") : PcrText.T("pcr.guide.review.view.show_identity_9");
                cell.Children.Add(Note(confirmationText));
            }
            var inPlan = conditionRows.Any(c => c.UnitId == member.UnitId && c.Field == "持有");
            var owned = snapshotConfirmed.IsChecked == true && factRows.Any(f => f.UnitId == member.UnitId && f.Field == "持有" && f.Value == "是" && f.Confirmed);
            cell.Children.Add(Note(PcrText.T("pcr.guide.review.view.show_identity_12", inPlan ? PcrText.T("pcr.guide.review.view.show_identity_10") : PcrText.T("pcr.guide.review.view.show_identity_11"), owned ? PcrText.T("pcr.clan.guide.view.update_simulation_2") : PcrText.T("pcr.clan.guide.view.update_simulation"))));
            rows.Children.Add(cell);
        }
        identityPanel.Children.Add(rows);
        identityPanel.Children.Add(Note(PcrText.T("pcr.guide.review.view.show_identity_13")));
    }
    public void ConfirmPortrait(int index)
    {
        if (identity == null) throw new InvalidOperationException("请先载入原图。");
        identity.Confirm(index,Capture()); Invalidate();
        status.Text=PcrText.T("pcr.guide.review.view.confirm_portrait");
    }
    private void ResetOpening()
    { openingSets=PcrGuideTrial.SuggestedSets(Capture()); openingConfirmed.IsChecked=false; ShowOpening(); }
    private void ShowOpening()
    {
        openingPanel.Children.Clear();
        var input=new PcrGuideInput { Conditions=conditionRows.ToList() }; var suggested=openingSets ?? PcrGuideTrial.SuggestedSets(input);
        if (suggested == null) { openingPanel.Children.Add(Note(PcrText.T("pcr.guide.review.view.show_opening"))); return; }
        if (openingSets == null && identity?.ImportedSource == null && identity?.Valid()==true && identity.Stage is not ("红焰深域 8-3" or "红焰深域 8-4" or "红焰深域 8-5" or "红焰深域 8-6"))
            suggested=suggested.ToDictionary(p=>p.Key,p=>(bool?)true);
        foreach(var (id,value) in suggested)
        {
            var marks=string.Join(" / ",conditionRows.Where(c=>c.UnitId==id && c.Field is "SET" or "SET标记").Select(c=>c.Expected));
            string Label(bool? state) => PcrText.T("pcr.guide.review.view.label",
                catalog?.Units.FirstOrDefault(u => u.UnitId == id)?.Name ?? id.ToString(),
                state == true ? PcrText.T("pcr.interface.option.alpha_rewards_final.yes.label") : state == false ? PcrText.T("pcr.interface.option.alpha_rewards_final.no.label") : PcrText.T("pcr.clan.guide.view.update_simulation_9"),
                marks.Length == 0 ? PcrText.T("pcr.guide.review.view.label_2") : marks);
            var box=new CheckBox { IsThreeState=true, IsChecked=value, Content=Label(value), Width=164 };
            Avalonia.Automation.AutomationProperties.SetName(box, PcrText.T("pcr.guide.review.view.show_opening_2", id));
            box.IsCheckedChanged+=(_,_)=>{ openingSets ??= suggested.ToDictionary(p=>p.Key,p=>p.Value); openingSets[id]=box.IsChecked; box.Content=Label(box.IsChecked); openingConfirmed.IsChecked=false; Invalidate(); };
            openingPanel.Children.Add(box);
        }
    }
    public void ClearAccount()
    {
        var input = Capture(); input.Facts.Clear(); input.Snapshot = null; input.SnapshotConfirmed = false;
        input.AccountLabel = input.AccountServer = input.AccountVersion = input.AccountObservedOn = "";
        Display(input); Invalidate();
    }
    public async void ReadSnapshot()
    {
        if (syncCancel != null) return;
        if (readSnapshot == null) { status.Text = PcrText.T("pcr.guide.review.view.read_snapshot"); return; }
        using var cancel = new CancellationTokenSource();
        syncCancel = cancel; SetAccountBusy();
        status.Text = PcrText.T("pcr.guide.review.view.read_snapshot_2");
        try
        {
            var input = Capture();
            var fingerprint = PcrGuideReview.Fingerprint(input);
            var accountId = configuredAccount?.Invoke() ?? input.Snapshot?.AccountId;
            if (refreshCatalogRepository != null)
                input.Catalog = PcrGuideData.RefreshCatalog(input.Catalog, refreshCatalogRepository);
            var stamp = input.Catalog != null && accountId != null ? accounts.Stamp(input.Catalog, accountId) : null;
            var bytes = await readSnapshot(input, cancel.Token);
            cancel.Token.ThrowIfCancellationRequested();
            if (fingerprint != PcrGuideReview.Fingerprint(Capture()))
            { status.Text = PcrText.T("pcr.guide.review.view.read_snapshot_3"); return; }
            accountId ??= Newtonsoft.Json.Linq.JObject.Parse(System.Text.Encoding.UTF8.GetString(bytes))["account_id"]?.ToString() ?? "";
            PublishSnapshot(input, bytes, "protocol-account-snapshot.json", accountId, stamp);
        }
        catch (OperationCanceledException) { status.Text = PcrText.T("pcr.guide.review.view.read_snapshot_4"); }
        catch (Exception ex)
        { status.Text = ex is InvalidOperationException or InvalidDataException ? ex.Message : PcrText.T("pcr.guide.review.view.read_snapshot_5"); }
        finally { syncCancel = null; SetAccountBusy(); }
    }
    private async void PickData(bool account)
    {
        try
        {
            var storage = TopLevel.GetTopLevel(this)?.StorageProvider ?? throw new InvalidOperationException("本机文件选择器不可用。");
            var files = await storage.OpenFilePickerAsync(new FilePickerOpenOptions { Title = account ? PcrText.T("pcr.guide.review.view.pick_data") : PcrText.T("pcr.guide.review.view.pcr_guide_review_view_16"),
                AllowMultiple = false, FileTypeFilter = [new FilePickerFileType("JSON") { Patterns = ["*.json"] }] });
            if (files.Count != 1) return;
            var path = files[0].TryGetLocalPath() ?? throw new InvalidDataException("请选择本机文件。");
            var bytes = PcrGuideData.ReadLocal(path);
            if (account) ImportSnapshot(bytes, Path.GetFileName(path)); else ImportCatalog(bytes, Path.GetFileName(path));
        }
        catch (Exception ex) { status.Text = PcrText.T("pcr.guide.review.view.pick_data_2", ex.Message); }
    }
}
