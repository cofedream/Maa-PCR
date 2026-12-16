using System.Linq;
using Avalonia;
using Avalonia.Controls;
using Avalonia.Controls.Templates;
using Avalonia.Data;
using Avalonia.Layout;
using Avalonia.Markup.Xaml;

namespace MFAAvalonia.Pcr;

// Shared settings row for one screenshot scheme. The Labyrinth page embeds this
// control, and any other profile offering the same MAA-level option embeds it too,
// so the dropdown, labels, validation and read-only performance note cannot drift
// between profiles. The owning settings object stores its own value via Backend.
public partial class PcrCaptureSchemeSelector : UserControl
{
    public static readonly StyledProperty<string> BackendProperty = AvaloniaProperty.Register<
        PcrCaptureSchemeSelector, string>(nameof(Backend), PcrCaptureScheme.Default,
        defaultBindingMode: BindingMode.TwoWay);

    private bool syncing;

    public string Backend
    {
        get => GetValue(BackendProperty);
        set => SetValue(BackendProperty, value);
    }

    public PcrCaptureSchemeSelector()
    {
        AvaloniaXamlLoader.Load(this);
        var selector = this.FindControl<ComboBox>("Selector")!;
        selector.ItemsSource = PcrCaptureScheme.Options;
        // Render the player-facing label, never the option record's ToString().
        selector.ItemTemplate = new FuncDataTemplate<PcrScreenshotBackendOption>((option, _) =>
            new TextBlock {
                Text = option?.Label ?? string.Empty,
                VerticalAlignment = VerticalAlignment.Center });
        selector.SelectionChanged += (_, _) =>
        {
            if (syncing || selector.SelectedItem is not PcrScreenshotBackendOption option) return;
            SetCurrentValue(BackendProperty, option.Value);
        };
        Refresh();
    }

    protected override void OnPropertyChanged(AvaloniaPropertyChangedEventArgs change)
    {
        base.OnPropertyChanged(change);
        if (change.Property == BackendProperty) Refresh();
    }

    private void Refresh()
    {
        var value = PcrCaptureScheme.Normalize(Backend);
        syncing = true;
        try
        {
            this.FindControl<ComboBox>("Selector")!.SelectedItem =
                PcrCaptureScheme.Options.FirstOrDefault(option => option.Value == value);
        }
        finally
        {
            syncing = false;
        }
        this.FindControl<TextBlock>("Note")!.Text = PcrCaptureScheme.Note(value);
    }
}
