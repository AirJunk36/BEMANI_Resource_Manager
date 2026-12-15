using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Controls;
using Windows.Media.Playback;
using static IIDXResourceViewer.I18n;

namespace IIDXResourceViewer;

internal static class AudioRates
{
    internal static readonly double[] Values = [.5, .75, 1, 1.25, 2];
    internal static readonly string[] Labels = ["0.5×", "0.75×", "1.0×", "1.25×", "2.0×"];
    internal static double Selected(ComboBox picker) =>
        picker.SelectedIndex is >= 0 and < 5 ? Values[picker.SelectedIndex] : 1;

    internal static void Localize(ComboBox picker) {
        AutomationProperties.SetName(picker,Tr("音频倍速"));
        ToolTipService.SetToolTip(picker,Tr("音频倍速"));
    }
    internal static ComboBox Picker(MediaPlayer player) {
        var picker = new ComboBox { ItemsSource=Labels, SelectedIndex=2, Width=86, Tag="data" };
        Localize(picker);
        picker.SelectionChanged += (_,_) => {
            if (player.Source is not null) player.PlaybackSession.PlaybackRate=Selected(picker);
        };
        return picker;
    }
}
