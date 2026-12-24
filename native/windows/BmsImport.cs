using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Windows.Storage.Pickers;
using static IIDXResourceViewer.I18n;

namespace IIDXResourceViewer;

public sealed record BmsSlot(int Id, string Name);
public sealed record BmsChart(string Path, string File, int Slot, int Level, bool Included, string Table_level, List<BmsSlot> Slots)
{
    public BmsChart KeepEdits(BmsChart original, int slot, int level, bool included) => this with {
        Slot = slot != original.Slot && Slots.Any(s => s.Id == slot) ? slot : Slot,
        Level = level != original.Level ? level : Level,
        Included = included != original.Included ? included : Included
    };
}
public sealed record BmsSource(string Title, string Artist, int Version, int? Default_id, List<int> Occupied,
                               int? Table_matches, List<BmsChart> Charts, List<string> Warnings);
public sealed record BmsExportReply(string Folder, List<string> Warnings);

public sealed partial class MainWindow
{
    private async Task<Windows.Storage.StorageFile?> PickBmsDatabase()
    {
        var picker = new FileOpenPicker();
        picker.FileTypeFilter.Add(".bin");
        InitializePicker(picker);
        return await picker.PickSingleFileAsync();
    }

    private static Task<BmsSource> ReadBmsFolder(Backend worker, string path, string database, string tableUrl = "") =>
        worker.Request<BmsSource>("bms_import_info", new() {
            ["folder"] = path, ["database"] = database, ["table_url"] = tableUrl
        });

    private async void BmsImport_Click(object sender, RoutedEventArgs e)
    {
        if (working || mediaDialogOpen) return;
        Pause();
        mediaDialogOpen = true;
        try {
            var bms = new FolderPicker();
            bms.FileTypeFilter.Add("*");
            InitializePicker(bms);
            var folder = await bms.PickSingleFolderAsync();
            if (folder is null) return;

            bool hasDefault = File.Exists(Path.Combine(home, "bms-reference", "data", "info", "0", "music_data.bin"));
            string database = "";
            if (!hasDefault) {
                Status.Text = Tr("内置曲库不可用，请选择参考曲库");
                var reference = await PickBmsDatabase();
                if (reference is null) return;
                database = reference.Path;
            }

            using var worker = new Backend(home, background: true);
            Busy(true, "正在读取 BMS…");
            Task<BmsSource> ReadSource(string reference, string tableUrl = "") =>
                ReadBmsFolder(worker, folder.Path, reference, tableUrl);
            BmsSource source;
            try {
                source = await ReadSource(database);
            } finally { Busy(false); }

            var choices = await BmsOptions(source, database, hasDefault, ReadSource);
            if (choices is null) return;
            Busy(true, "正在转换 BMS…");
            try {
                var reply = await worker.Request<BmsExportReply>("bms_export", choices);
                Status.Text = Tr("已导出：" + reply.Folder);
                Warn(reply.Warnings);
            } finally { Busy(false); }
        } catch (Exception ex) { ShowError(ex); }
        finally { mediaDialogOpen = false; }
    }

    private async Task<Dictionary<string, object>?> BmsOptions(BmsSource source, string database, bool hasDefault,
                                                              Func<string, string, Task<BmsSource>> readSource)
    {
        var box = new TextBox { Header = Tr("歌曲编号"), Text = source.Default_id?.ToString() ?? "", MaxLength = 5 };
        var bga = new CheckBox { Content = Tr("导出视频 BGA"), IsChecked = true };
        var notice = new TextBlock { TextWrapping = TextWrapping.Wrap };
        var title = new TextBlock { Tag = "data", TextWrapping = TextWrapping.Wrap };
        var referenceLabel = new TextBlock { TextTrimming = TextTrimming.CharacterEllipsis, Tag = "data" };
        var changeDb = new Button { Content = Tr("参考曲库") };
        var resetDb = new Button { Content = Tr("用内置曲库") };
        var referenceRow = new WrapPanel { Spacing = 8 };
        referenceRow.Children.Add(changeDb);
        referenceRow.Children.Add(resetDb);
        var table = new TextBox { Header = Tr("联网难度表"), PlaceholderText = "https://",
                                  MinWidth = 275 };
        var fetch = new Button { Content = Tr("获取难度表"), VerticalAlignment = VerticalAlignment.Bottom };
        var tableRow = new WrapPanel { Spacing = 8 };
        tableRow.Children.Add(table);
        tableRow.Children.Add(fetch);
        var tableStatus = new TextBlock { TextWrapping = TextWrapping.Wrap, Visibility = Visibility.Collapsed };
        var warnings = new TextBlock { TextWrapping = TextWrapping.Wrap, IsTextSelectionEnabled = true };
        var rows = new StackPanel { Spacing = 8 };
        var fields = new List<(BmsChart Chart, CheckBox Include, ComboBox Slot, ComboBox Level)>();
        var body = new StackPanel { Spacing = 12 };
        body.Children.Add(title);
        body.Children.Add(referenceLabel);
        body.Children.Add(referenceRow);
        body.Children.Add(tableRow);
        body.Children.Add(tableStatus);
        body.Children.Add(warnings);
        body.Children.Add(box);
        body.Children.Add(new TextBlock { Text = Tr("谱面 · 难度槽 · 等级") });
        body.Children.Add(rows);
        body.Children.Add(bga);
        body.Children.Add(notice);
        var dialog = new ContentDialog { XamlRoot = Root.XamlRoot, RequestedTheme = Root.RequestedTheme,
            Title = Tr("转换 BMS"), PrimaryButtonText = Tr("导出 Omnimix 包"), CloseButtonText = Tr("取消"),
            Content = new ScrollViewer { Content = body, MaxHeight = 480 } };
        bool loading = false;
        var options = dialog.Content;
        BmsChartPreview? preview = null;
        async Task PreviewChart(BmsChart chart) {
            if (loading || preview is not null) return;
            preview = new BmsChartPreview(InitializePicker) { Height=Math.Clamp(Root.XamlRoot.Size.Height-290,180,440) };
            dialog.Title = new TextBlock { Text=chart.File, Tag="data", TextTrimming=TextTrimming.CharacterEllipsis };
            dialog.PrimaryButtonText=""; dialog.IsPrimaryButtonEnabled=false;
            dialog.CloseButtonText=Tr("返回");
            dialog.Content=preview;
            await preview.Load(home,chart.Path);
        }
        HashSet<int> occupied = new();

        void Validate()
        {
            var slots = fields.Where(f => f.Include.IsChecked == true && f.Slot.SelectedIndex >= 0)
                              .Select(f => f.Chart.Slots[f.Slot.SelectedIndex].Id).ToArray();
            var message = !int.TryParse(box.Text, out int songID) || songID is < 1 or > 99999 ? "歌曲编号范围为 1–99999"
                : occupied.Contains(songID) ? "歌曲编号已被占用"
                : slots.Length != slots.Distinct().Count() ? "难度槽重复" : "";
            notice.Text = Tr(message);
            notice.Visibility = message.Length == 0 ? Visibility.Collapsed : Visibility.Visible;
            dialog.IsPrimaryButtonEnabled = !loading && slots.Length > 0 && message.Length == 0;
            fetch.IsEnabled = !loading && !string.IsNullOrWhiteSpace(table.Text);
        }

        void Apply(BmsSource info)
        {
            if (box.Text.Length == 0 || box.Text == source.Default_id?.ToString())
                box.Text = info.Default_id?.ToString() ?? "";
            source = info;
            title.Text = $"{info.Title} · {info.Artist} · IIDX {info.Version}";
            referenceLabel.Text = database.Length == 0 ? Tr("内置 IIDX 34 曲库") : database;
            resetDb.Visibility = database.Length > 0 && hasDefault ? Visibility.Visible : Visibility.Collapsed;
            occupied = info.Occupied.ToHashSet();
            warnings.Text = string.Join("\n", info.Warnings.Select(Tr));
            warnings.Visibility = info.Warnings.Count == 0 ? Visibility.Collapsed : Visibility.Visible;
            var previous = fields.ToDictionary(f => f.Chart.Path);
            rows.Children.Clear();
            fields.Clear();
            foreach (var suggestion in info.Charts) {
                var chart = suggestion;
                var selected = chart;
                if (previous.TryGetValue(chart.Path, out var old) && old.Slot.SelectedIndex >= 0) {
                    if (info.Table_matches is null && chart.Slots.SequenceEqual(old.Chart.Slots)) chart = old.Chart;
                    selected = chart.KeepEdits(old.Chart, old.Chart.Slots[old.Slot.SelectedIndex].Id,
                                               old.Level.SelectedIndex + 1, old.Include.IsChecked == true);
                }
                string text = chart.Table_level.Length == 0 ? chart.File : $"{chart.File} · {chart.Table_level}";
                var include = new CheckBox { Content = new TextBlock { Text = text, Tag = "data",
                    TextTrimming = TextTrimming.CharacterEllipsis }, IsChecked = selected.Included, MinWidth = 0 };
                ToolTipService.SetToolTip(include, text);
                var slot = new ComboBox { ItemsSource = chart.Slots.Select(x => x.Name).ToList(), MinWidth = 144,
                                          SelectedIndex = chart.Slots.FindIndex(x => x.Id == selected.Slot) };
                var level = new ComboBox { ItemsSource = Enumerable.Range(1, 12).ToList(), SelectedIndex = selected.Level - 1 };
                var row = new Grid { ColumnSpacing = 8 };
                row.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
                row.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
                row.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
                row.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
                var play = new Button { Content=Tr("预览"), Padding=new Thickness(8,4,8,4) };
                ToolTipService.SetToolTip(play,Tr("预览谱面"));
                play.Click += async (_,_) => await PreviewChart(chart);
                row.Children.Add(include);
                Grid.SetColumn(slot, 1); row.Children.Add(slot);
                Grid.SetColumn(level, 2); row.Children.Add(level);
                Grid.SetColumn(play, 3); row.Children.Add(play);
                rows.Children.Add(row);
                fields.Add((chart, include, slot, level));
                slot.SelectionChanged += (_, _) => Validate();
                include.Checked += (_, _) => Validate();
                include.Unchecked += (_, _) => Validate();
            }
        }

        void SetTableStatus(string message)
        {
            tableStatus.Text = Tr(message);
            tableStatus.Visibility = message.Length == 0 ? Visibility.Collapsed : Visibility.Visible;
        }

        async Task Refresh(string reference, string tableUrl)
        {
            loading = true;
            SetTableStatus(tableUrl.Length == 0 ? "正在读取 BMS…" : "正在获取难度表…");
            changeDb.IsEnabled = resetDb.IsEnabled = false;
            Validate();
            try {
                var info = await readSource(reference, tableUrl);
                database = reference;
                Apply(info);
                SetTableStatus(info.Table_matches is int count ? $"已匹配难度表中的 {count} 张谱面" : "");
            } catch (Exception ex) { SetTableStatus(ex.Message); }
            finally {
                loading = false;
                changeDb.IsEnabled = resetDb.IsEnabled = true;
                Validate();
            }
        }

        changeDb.Click += async (_, _) => {
            try {
                var selected = await PickBmsDatabase();
                if (selected is not null) await Refresh(selected.Path, "");
            } catch (Exception ex) { SetTableStatus(ex.Message); }
        };
        resetDb.Click += async (_, _) => await Refresh("", "");
        fetch.Click += async (_, _) => await Refresh(database, table.Text.Trim());
        table.TextChanged += (_, _) => Validate();
        box.TextChanged += (_, _) => Validate();
        dialog.Closing += (_, args) => {
            if (loading) args.Cancel = true;
            if (preview is null) return;
            args.Cancel = true;
            preview.Dispose(); preview=null;
            dialog.Title = Tr("转换 BMS"); dialog.Content=options;
            dialog.PrimaryButtonText=Tr("导出 Omnimix 包"); dialog.CloseButtonText=Tr("取消");
            Validate();
        };
        // Keep edits if the user cancels the destination picker or the ID already exists there.
        string? output = null;
        dialog.PrimaryButtonClick += async (_, args) => {
            var pending = args.GetDeferral();
            args.Cancel = true;
            try {
                var destination = new FolderPicker { CommitButtonText = Tr("输出文件夹") };
                destination.FileTypeFilter.Add("*");
                InitializePicker(destination);
                var selected = await destination.PickSingleFolderAsync();
                if (selected is null || !int.TryParse(box.Text, out var id)) return;
                if (Path.Exists(Path.Combine(selected.Path, $"BMS_{id:D5}"))) {
                    SetTableStatus("输出文件夹已存在，请选择不同的歌曲编号或输出目录");
                    box.Focus(FocusState.Programmatic);
                    box.SelectAll();
                    return;
                }
                output = selected.Path;
                args.Cancel = false;
            } catch (Exception ex) { SetTableStatus(ex.Message); }
            finally { pending.Complete(); }
        };
        Apply(source);
        Validate();
        try { if (await dialog.ShowAsync() != ContentDialogResult.Primary) return null; }
        finally { preview?.Dispose(); }
        return new() {
            ["output"] = output!, ["song_id"] = int.Parse(box.Text), ["include_bga"] = bga.IsChecked == true, ["database"] = database,
            ["charts"] = fields.Where(field => field.Include.IsChecked == true).Select(field => new Dictionary<string, object> {
                ["path"] = field.Chart.Path, ["slot"] = field.Chart.Slots[field.Slot.SelectedIndex].Id,
                ["level"] = field.Level.SelectedIndex + 1
            }).ToArray()
        };
    }
}
