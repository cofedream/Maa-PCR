using Avalonia.Controls;
using Avalonia.Interactivity;
using Avalonia.Markup.Xaml;

namespace MFAAvalonia.Pcr;

// The dialog is bound to the existing labyrinth profile. It never copies credentials or creates a second account store.
public partial class PcrSharedAccountView : UserControl
{
    public PcrSharedAccountView() => AvaloniaXamlLoader.Load(this);
    private void CloseClick(object? sender, RoutedEventArgs e) => (TopLevel.GetTopLevel(this) as Window)?.Close();
}