using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Windows.Storage.Pickers;
using static IIDXResourceViewer.I18n;

namespace IIDXResourceViewer;

public sealed record BmsSlot(int Id, string Name);
public sealed record BmsChart(string Path, string File, int Slot, int Level, List<BmsSlot> Slots);
public sealed record BmsSource(string Title, string Artist, int Version, int? Default_id, List<int> Occupied, List<BmsChart> Charts);
public sealed record BmsExportReply(string Folder, List<string> Warnings);

public sealed partial class MainWindow
{
    private async void BmsImport_Click(object sender, RoutedEventArgs e)
    {
        if (working || mediaDialogOpen) return;
        Pause();
        mediaDialogOpen = true;
        try {
            var bms = new FileOpenPicker();
            foreach (var ext in new[] { ".bms", ".bme", ".bml" }) bms.FileTypeFilter.Add(ext);
            InitializePicker(bms);
            var files = await bms.PickMultipleFilesAsync();
            if (files.Count == 0) return;

            var table = new FileOpenPicker();
            table.FileTypeFilter.Add(".bin");
            InitializePicker(table);
            var database = await table.PickSingleFileAsync();
            if (database is null) return;

            var destination = new FolderPicker();
            destination.FileTypeFilter.Add("*");
            InitializePicker(destination);
            var output = await destination.PickSingleFolderAsync();
            if (output is null) return;

            using var worker = new Backend(home, background: true);
            Busy(true, "正在读取 BMS…");
            BmsSource source;
            try {
                source = await worker.Request<BmsSource>("bms_import_info", new() {
                    ["charts"] = files.Select(file => file.Path).ToArray(), ["database"] = database.Path
                });
            } finally { Busy(false); }

            var choices = await BmsOptions(source);
            if (choices is null) return;
            Busy(true, "正在转换 BMS…");
            try {
                choices["database"] = database.Path;
                choices["output"] = output.Path;
                var reply = await worker.Request<BmsExportReply>("bms_export", choices);
                Status.Text = Tr("已导出：" + reply.Folder);
                Warn(reply.Warnings);
            } finally { Busy(false); }
        } catch (Exception ex) { ShowError(ex); }
        finally { mediaDialogOpen = false; }
    }

    private async Task<Dictionary<string, object>?> BmsOptions(BmsSource source)
    {
        var occupied = source.Occupied.ToHashSet();
        var rows = new StackPanel { Spacing = 8 };
        var fields = new List<(string Path, ComboBox Slot, ComboBox Level)>();
        foreach (var chart in source.Charts) {
            var slot = new ComboBox { ItemsSource = chart.Slots.Select(x => x.Name).ToList(), MinWidth = 144 };
            slot.SelectedIndex = chart.Slots.FindIndex(x => x.Id == chart.Slot);
            var level = new ComboBox { ItemsSource = Enumerable.Range(1, 12).ToList(), SelectedIndex = chart.Level - 1 };
            var row = new Grid { ColumnSpacing = 8 };
            row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
            row.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            row.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
            row.Children.Add(new TextBlock { Text = chart.File, Tag = "data", TextTrimming = TextTrimming.CharacterEllipsis,
                                             VerticalAlignment = VerticalAlignment.Center });
            Grid.SetColumn(slot, 1); row.Children.Add(slot);
            Grid.SetColumn(level, 2); row.Children.Add(level);
            rows.Children.Add(row);
            fields.Add((chart.Path, slot, level));
        }
        var box = new TextBox { Header = Tr("歌曲编号"), Text = source.Default_id?.ToString() ?? "", MaxLength = 5 };
        var bga = new CheckBox { Content = Tr("导出视频 BGA"), IsChecked = true };
        var notice = new TextBlock { TextWrapping = TextWrapping.Wrap };
        var body = new StackPanel { Spacing = 12 };
        body.Children.Add(new TextBlock { Text = $"{source.Title} · {source.Artist} · IIDX {source.Version}",
                                          Tag = "data", TextWrapping = TextWrapping.Wrap });
        body.Children.Add(box);
        body.Children.Add(new TextBlock { Text = Tr("谱面 · 难度槽 · 等级") });
        body.Children.Add(new ScrollViewer { Content = rows, MaxHeight = 265 });
        body.Children.Add(bga);
        body.Children.Add(notice);
        var dialog = new ContentDialog { XamlRoot = Root.XamlRoot, RequestedTheme = Root.RequestedTheme,
            Title = Tr("转换 BMS"), PrimaryButtonText = Tr("导出 Omnimix 包"), CloseButtonText = Tr("取消"), Content = body };

        int[] SelectedSlots() => fields.Select((field, index) => source.Charts[index].Slots[field.Slot.SelectedIndex].Id).ToArray();

        void Validate()
        {
            var slots = SelectedSlots();
            var message = !int.TryParse(box.Text, out int songID) || songID is < 1 or > 99999 ? "歌曲编号范围为 1–99999"
                : occupied.Contains(songID) ? "歌曲编号已被占用"
                : slots.Length != slots.Distinct().Count() ? "难度槽重复" : "";
            notice.Text = Tr(message);
            notice.Visibility = message.Length == 0 ? Visibility.Collapsed : Visibility.Visible;
            dialog.IsPrimaryButtonEnabled = message.Length == 0;
        }

        box.TextChanged += (_, _) => Validate();
        foreach (var field in fields) field.Slot.SelectionChanged += (_, _) => Validate();
        Validate();
        if (await dialog.ShowAsync() != ContentDialogResult.Primary) return null;
        var selected = SelectedSlots();
        return new() {
            ["song_id"] = int.Parse(box.Text), ["include_bga"] = bga.IsChecked == true,
            ["charts"] = fields.Select((field, index) => new Dictionary<string, object> {
                ["path"] = field.Path, ["slot"] = selected[index], ["level"] = field.Level.SelectedIndex + 1
            }).ToArray()
        };
    }
}
