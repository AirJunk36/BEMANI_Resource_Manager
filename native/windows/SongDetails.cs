using static IIDXResourceViewer.I18n;
using Microsoft.UI.Text;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;
using Microsoft.UI.Xaml.Media.Imaging;
using Windows.Storage;
using Windows.Storage.Pickers;

namespace IIDXResourceViewer;

internal sealed record DetailChart(int Id, string Label, string Bpm, double Seconds, int Count, int Holds,
    int Scratch, int Fx, int Lasers, int Chain, int Max_ex, int Bars, int Pages, int Per_page,
    string? Jacket, string? Radar_image)
{
    public string Range(int page) => $"{1 + Per_page * page}–{Math.Min(Bars, Per_page * (page + 1))}";
}

internal sealed record SongDetails(string Game, string Code, string Title, string Artist, string Genre,
    string? Jacket, int Default_chart, DetailChart[] Charts, string[] Warnings);

public sealed partial class MainWindow
{
    private static async Task<BitmapImage?> SheetBitmap(string? path, int width = 0)
    {
        if (string.IsNullOrEmpty(path)) return null;
        var file = await StorageFile.GetFileFromPathAsync(path);
        using var stream = await file.OpenReadAsync();
        var image = new BitmapImage { DecodePixelWidth = width };
        await image.SetSourceAsync(stream);
        return image;
    }

    private async Task ShowSongDetails(int token)
    {
        var loading = new ProgressRing { IsActive = true, Width = 36, Height = 36 };
        SongPreviewHost.Children.Add(loading);
        SongDetails data;
        try { data = await Request<SongDetails>("song_details"); }
        finally { loading.IsActive = false; if (token == generation) SongPreviewHost.Children.Remove(loading); }
        if (token != generation) return;
        Warn(data.Warnings);

        static TextBlock Label(string value, double size, bool bold = false) => new() {
            Text = value, Tag = "data", FontSize = size, FontWeight = bold ? FontWeights.SemiBold : FontWeights.Normal,
            TextTrimming = TextTrimming.CharacterEllipsis, IsTextSelectionEnabled = true
        };
        static T Named<T>(T element, string name) where T : FrameworkElement {
            AutomationProperties.SetName(element, Tr(name));
            ToolTipService.SetToolTip(element, Tr(name));
            return element;
        }
        static Button IconButton(Symbol icon, string title) => Named(new Button {
            Content = new SymbolIcon(icon), MinWidth = 34, Padding = new Thickness(6, 3, 6, 3)
        }, title);
        static StackPanel Row() => new() { Orientation = Orientation.Horizontal, Spacing = 5 };

        var grid = new Grid { RowSpacing = 9, Padding = new Thickness(5, 6, 5, 0) };
        for (int i = 0; i < 3; i++) grid.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
        grid.RowDefinitions.Add(new RowDefinition { Height = new GridLength(1, GridUnitType.Star) });
        var heading = new Grid { ColumnSpacing = 10 };
        heading.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        heading.ColumnDefinitions.Add(new ColumnDefinition { Width = new GridLength(1, GridUnitType.Star) });
        heading.ColumnDefinitions.Add(new ColumnDefinition { Width = GridLength.Auto });
        var art = new Image { MaxWidth = 90, Height = 70, Stretch = Stretch.Uniform, Visibility = Visibility.Collapsed };
        var metadata = new StackPanel { Spacing = 2, VerticalAlignment = VerticalAlignment.Center };
        metadata.Children.Add(Label(string.Join("  ·  ", new[] { data.Game, data.Code, data.Genre }
            .Where(x => !string.IsNullOrEmpty(x))), 12));
        metadata.Children.Add(Named(Label(data.Title, 19, true), data.Title));
        if (data.Artist.Length > 0) metadata.Children.Add(Named(Label(data.Artist, 14), data.Artist));
        var radar = new Image { Width = 100, Height = 69 };
        var graph = new Image { Width = 370, MaxHeight = 255, Stretch = Stretch.Uniform };
        var showRadar = Named(new Button { Content = radar, Padding = new Thickness(0),
            Visibility = Visibility.Collapsed, Flyout = new Flyout { Content = graph } }, "乐曲雷达");
        Grid.SetColumn(metadata, 1);
        Grid.SetColumn(showRadar, 2);
        heading.Children.Add(art); heading.Children.Add(metadata); heading.Children.Add(showRadar);
        grid.Children.Add(heading);
        SongPreviewHost.Children.Add(grid);

        var stats = new WrapPanel { Spacing = 14 };
        var controls = new WrapPanel { Spacing = 8 };
        var canvas = new Grid();
        Grid.SetRow(stats, 1); Grid.SetRow(controls, 2); Grid.SetRow(canvas, 3);
        grid.Children.Add(stats); grid.Children.Add(controls); grid.Children.Add(canvas);
        if (data.Charts.Length == 0) {
            canvas.Children.Add(new TextBlock { Text = Tr("无可用谱面"), HorizontalAlignment = HorizontalAlignment.Center,
                VerticalAlignment = VerticalAlignment.Center });
            art.Source = await SheetBitmap(data.Jacket, 180);
            if (art.Source != null) art.Visibility = Visibility.Visible;
            return;
        }
        var choice = Named(new ComboBox { Name = "SongDifficulty", ItemsSource = data.Charts.Select(c => c.Label).ToArray(),
            MinWidth = 120, MaxWidth = 208 }, "选择难度");
        var prev = IconButton(Symbol.Back, "上一页");
        var next = IconButton(Symbol.Forward, "下一页");
        var pages = Named(new ComboBox { Name = "SheetPage", MinWidth = 99 }, "小节");
        var nav = Row(); nav.Children.Add(prev); nav.Children.Add(pages); nav.Children.Add(next);
        var minus = IconButton(Symbol.ZoomOut, "缩小");
        var plus = IconButton(Symbol.ZoomIn, "放大");
        var save = Named(new Button { Content = "PNG" }, "导出整张谱面");
        var actions = Row(); actions.Children.Add(minus); actions.Children.Add(plus); actions.Children.Add(save);
        controls.Children.Add(choice); controls.Children.Add(nav); controls.Children.Add(actions);

        var sheet = Named(new Image { Name = "ChartSheet", Stretch = Stretch.Uniform, VerticalAlignment = VerticalAlignment.Top,
            HorizontalAlignment = HorizontalAlignment.Left }, "谱面图片");
        ToolTipService.SetToolTip(sheet, Tr("由下往上读谱"));
        var scroll = new ScrollViewer { Content = sheet, HorizontalScrollMode = ScrollMode.Enabled,
            HorizontalScrollBarVisibility = ScrollBarVisibility.Auto, VerticalScrollBarVisibility = ScrollBarVisibility.Auto };
        canvas.Children.Add(scroll); canvas.Children.Add(loading);
        var chart = data.Charts.FirstOrDefault(c => c.Id == data.Default_chart) ?? data.Charts[0];
        int revision = 0;
        double zoom = 1;
        void Scale(double value) {
            zoom = Math.Clamp(value, 1, 4);
            minus.IsEnabled = zoom > 1;
            plus.IsEnabled = zoom < 4;
            sheet.Width = Math.Max(1, scroll.ActualWidth * zoom);
        }
        scroll.SizeChanged += (_, _) => Scale(zoom);
        minus.Click += (_, _) => Scale(zoom - .5);
        plus.Click += (_, _) => Scale(zoom + .5);
        prev.Click += (_, _) => pages.SelectedIndex--;
        next.Click += (_, _) => pages.SelectedIndex++;
        save.Click += async (_, _) => {
            if (token != generation) return;
            save.IsEnabled = false;
            var current = chart;
            try {
                var picker = new FolderPicker();
                picker.FileTypeFilter.Add("*"); InitializePicker(picker);
                var folder = await picker.PickSingleFolderAsync();
                if (folder == null || token != generation) return;
                string name = ExportName($"{data.Game}_{data.Code}_{current.Label.Replace(' ', '_')}_chart",
                    replaced:package?.Modified == true);
                Status.Text = Tr("正在导出…");
                var result = await Request<ExportReply>("export_song_sheet", new() {
                    ["chart"] = current.Id, ["target"] = Path.Combine(folder.Path, name + ".png") });
                if (token == generation) Status.Text = Tr("已导出：" + result.Path);
            } catch (Exception ex) { if (token == generation) ShowError(ex); }
            finally { save.IsEnabled = true; }
        };
        pages.SelectionChanged += async (_, _) => {
            int page = pages.SelectedIndex;
            if (page < 0 || token != generation) return;
            int draw = ++revision;
            prev.IsEnabled = page > 0; next.IsEnabled = page + 1 < chart.Pages;
            sheet.Source = null;
            loading.IsActive = true;
            bool Current() => token == generation && draw == revision;
            try {
                await Task.Delay(40);
                if (!Current()) return;
                var file = await Request<ExportReply>("song_sheet", new() { ["chart"] = chart.Id, ["page"] = page });
                if (!Current()) return;
                var image = await SheetBitmap(file.Path);
                if (!Current()) return;
                sheet.Source = image;
                scroll.ChangeView(0, 0, null, true);
            } catch (Exception ex) { if (Current()) ShowError(ex); }
            finally { if (Current()) loading.IsActive = false; }
        };
        void Metric(string key, object value) {
            var stack = new StackPanel();
            stack.Children.Add(new TextBlock { FontSize = 11, Text = Tr(key), Opacity = .7 });
            stack.Children.Add(Label(value.ToString()!, 14, true));
            stats.Children.Add(stack);
        }
        choice.SelectionChanged += async (_, _) => {
            if (choice.SelectedIndex < 0 || token != generation) return;
            chart = data.Charts[choice.SelectedIndex];
            var selected = chart;
            stats.Children.Clear();
            Metric("BPM", chart.Bpm); Metric("小节", chart.Bars);
            Metric("时长", $"{(int)chart.Seconds / 60}:{(int)chart.Seconds % 60:00}");
            if (data.Game == "SDVX") {
                Metric("CHAIN", chart.Chain); Metric("BT / FX", $"{chart.Count - chart.Fx} / {chart.Fx}");
                Metric("激光", chart.Lasers);
            } else {
                Metric("NOTES", chart.Count); Metric("转盘", chart.Scratch);
            }
            Metric("长条", chart.Holds); Metric("MAX EX", chart.Max_ex);
            nav.Visibility = chart.Pages > 1 ? Visibility.Visible : Visibility.Collapsed;
            pages.SelectedIndex = -1;
            pages.ItemsSource = Enumerable.Range(0, chart.Pages).Select(chart.Range).ToArray();
            pages.SelectedIndex = 0;
            art.Visibility = showRadar.Visibility = Visibility.Collapsed;
            try {
                var cover = await SheetBitmap(selected.Jacket ?? data.Jacket, 180);
                var picture = await SheetBitmap(selected.Radar_image);
                if (token != generation || selected != chart) return;
                art.Source = cover; radar.Source = graph.Source = picture;
                if (cover != null) art.Visibility = Visibility.Visible;
                if (picture != null) showRadar.Visibility = Visibility.Visible;
            } catch (Exception ex) { if (token == generation && selected == chart) ShowError(ex); }
        };
        choice.SelectedIndex = Array.IndexOf(data.Charts, chart);
        I18n.Apply(grid);
    }
}
