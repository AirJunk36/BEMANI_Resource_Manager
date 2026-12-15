using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;
using Microsoft.UI.Xaml.Shapes;
using Windows.Media.Core;
using Windows.Media.Playback;
using Windows.UI;
using static IIDXResourceViewer.I18n;

namespace IIDXResourceViewer;

internal sealed record ChartTimeline(string Layout, double[][] Notes, double[][] Lasers, double[] Bars, double[][] Tempos);

// Long notes may already be in progress when the user seeks.
internal sealed class ChartTrack(double[][] events)
{
    private readonly double[] ends = EndIndex(events);
    private static double[] EndIndex(double[][] events) {
        double latest = 0;
        return events.Select(e => latest = Math.Max(latest,e[1])).ToArray();
    }
    public ReadOnlySpan<double[]> Visible(double start, double end) {
        int first = LowerBound(ends,start), last = first;
        while (last < events.Length && events[last][0] <= end) last++;
        return events.AsSpan(first,last-first);
    }
    public static int LowerBound(double[] values, double target) {
        int low = 0, high = values.Length;
        while (low < high) {
            int mid = (low + high) / 2;
            if (values[mid] < target) low = mid + 1; else high = mid;
        }
        return low;
    }
}

// Keep one small pool of vector shapes. The chart never requests frame images
// from the decoder or publishes its clock to the rest of the window.
internal sealed class ChartPanel : Grid, IDisposable
{
    private static SolidColorBrush Brush(byte r, byte g, byte b, byte alpha=255) =>
        new(Color.FromArgb(alpha,r,g,b));
    private readonly SolidColorBrush[] colors = [
        Brush(239,244,252), Brush(37,208,255), Brush(255,67,119), Brush(255,154,55)
    ];
    private readonly SolidColorBrush measure = Brush(255,255,255,55);
    private readonly MediaPlayer player;
    private readonly DispatcherTimer timer = new() { Interval = TimeSpan.FromMilliseconds(16) };
    private readonly Grid field = new() { Margin = new Thickness(8,0,8,0) };
    private readonly Canvas plots = new() { IsHitTestVisible=false };
    private readonly Grid lanes = new() { ColumnSpacing=1 };
    private readonly Grid labels = new() { Margin = new Thickness(8,0,8,0) };
    private readonly TextBlock title = new() { Tag="data", FontSize=12, VerticalAlignment=VerticalAlignment.Center, TextTrimming=TextTrimming.CharacterEllipsis };
    private readonly TextBlock bpm = new() { FontSize=12, VerticalAlignment=VerticalAlignment.Center };
    private readonly TextBlock message = new() { VerticalAlignment=VerticalAlignment.Center, HorizontalAlignment=HorizontalAlignment.Center,
        TextWrapping=TextWrapping.Wrap, Margin=new Thickness(10) };
    private readonly List<Rectangle> boxes = new();
    private readonly List<Line> lines = new();
    private readonly Slider seek = new() { Minimum=0, Maximum=1, StepFrequency=0.01, IsThumbToolTipEnabled=false, IsEnabled=false };
    private readonly TextBlock timecode = new() { VerticalAlignment=VerticalAlignment.Center,FontSize=11 };
    private readonly Button play = new() { Padding=new Thickness(7,4,7,4) };
    private readonly Button mute = new() { Padding=new Thickness(7,4,7,4) };
    private ChartTrack? notes, lasers;
    private int span = 3, tempoIndex = -1, usedBoxes, usedLines;
    private bool disposed, syncing;
    private bool? playing, muted;
    private int previousSecond=-1;
    internal Slider Seek => seek;
    internal double Position { get; private set; } = -1;
    internal ChartTimeline? Timeline { get; private set; }

    internal ChartPanel(MediaPlayer player, bool playButton=false) {
        this.player = player;
        RequestedTheme = ElementTheme.Dark;
        Background = Brush(16,21,31); CornerRadius = new CornerRadius(6);
        RowDefinitions.Add(new() { Height=new(34) });
        RowDefinitions.Add(new() { Height=new(1,GridUnitType.Star) });
        RowDefinitions.Add(new() { Height=new(24) });
        RowDefinitions.Add(new() { Height=new(38) });
        var header = new Grid { ColumnSpacing=10, Margin=new Thickness(10,0,6,0) };
        header.ColumnDefinitions.Add(new() { Width=new(1,GridUnitType.Star) });
        header.ColumnDefinitions.Add(new() { Width=GridLength.Auto });
        header.ColumnDefinitions.Add(new() { Width=GridLength.Auto });
        var menu = new MenuFlyout();
        var length = new Button { Content="3 s  ▾", FontSize=12, Padding=new Thickness(7,1,7,2), Flyout=menu };
        ToolTipService.SetToolTip(length, Tr("显示时长"));
        foreach (int value in new[] { 2,3,5 }) {
            var item = new MenuFlyoutItem { Text=$"{value} s" };
            item.Click += (_,_) => { span=value; length.Content=$"{value} s  ▾"; Draw(true); };
            menu.Items.Add(item);
        }
        header.Children.Add(title); SetColumn(bpm,1); header.Children.Add(bpm);
        SetColumn(length,2); header.Children.Add(length); Children.Add(header);
        field.Children.Add(lanes); field.Children.Add(plots);
        field.Children.Add(new Rectangle { Height=2, Fill=Brush(90,232,200), VerticalAlignment=VerticalAlignment.Bottom });
        SetRow(field,1); Children.Add(field);
        SetRow(labels,2); Children.Add(labels);
        SetRowSpan(message,3); Children.Add(message);
        // The system media controls hide their timeline at compact heights.
        var transport = new Grid { Margin=new Thickness(8,0,8,3), ColumnSpacing=8 };
        transport.ColumnDefinitions.Add(new() { Width=GridLength.Auto });
        transport.ColumnDefinitions.Add(new() { Width=new(1,GridUnitType.Star) });
        transport.ColumnDefinitions.Add(new() { Width=GridLength.Auto });
        transport.ColumnDefinitions.Add(new() { Width=GridLength.Auto });
        if (playButton) transport.Children.Add(play);
        SetColumn(seek,1); transport.Children.Add(seek);
        SetColumn(timecode,2); transport.Children.Add(timecode);
        SetColumn(mute,3); transport.Children.Add(mute);
        SetRow(transport,3); Children.Add(transport);
        play.Click += (_,_) => {
            if (player.PlaybackSession.PlaybackState==MediaPlaybackState.Playing) player.Pause();
            else if (player.Source is not null) player.Play();
        };
        mute.Click += (_,_) => { player.IsMuted=!player.IsMuted; Draw(true); };
        seek.ValueChanged += (_,args) => {
            if (!syncing && !disposed && player.Source is not null)
                player.PlaybackSession.Position=TimeSpan.FromSeconds(args.NewValue);
        };
        field.SizeChanged += (_,_) => {
            plots.Clip = new RectangleGeometry { Rect=new(0,0,field.ActualWidth,field.ActualHeight) };
            Draw(true);
        };
        timer.Tick += (_,_) => Draw(false);
        Loaded += (_,_) => { if (!disposed && Timeline is not null) { Draw(true); timer.Start(); } };
        Unloaded += (_,_) => timer.Stop();
        SetData(null);
    }

    internal void RefreshLanguage() {
        if (Timeline is not null) title.Text = $"{Timeline.Layout.ToUpperInvariant()}  ·  {Tr("音符")} {Timeline.Notes.Length}";
        AutomationProperties.SetName(this, Tr("谱面预览") + " " + title.Text);
        AutomationProperties.SetName(seek,Tr("播放进度"));
        SetIcon(play,playing==true ? Symbol.Pause : Symbol.Play,Tr(playing==true ? "暂停" : "播放"));
        SetIcon(mute,muted==true ? Symbol.Mute : Symbol.Volume,Tr(muted==true ? "取消静音" : "静音"));
    }
    private static void SetIcon(Button button, Symbol icon, string text) {
        button.Content=new SymbolIcon(icon);
        ToolTipService.SetToolTip(button,text); AutomationProperties.SetName(button,text);
    }
    internal void SetData(ChartTimeline? data, string? error = null) {
        if (disposed) return;
        timer.Stop(); Timeline=data; Position=-1; tempoIndex=-1; bpm.Text=title.Text="";
        plots.Children.Clear(); boxes.Clear(); lines.Clear();
        lanes.Children.Clear(); labels.Children.Clear(); lanes.ColumnDefinitions.Clear(); labels.ColumnDefinitions.Clear();
        notes=lasers=null;
        message.Text = error is null ? Tr("正在读取谱面…") : Tr(error);
        message.Visibility = data is null ? Visibility.Visible : Visibility.Collapsed;
        field.Visibility = data is null ? Visibility.Collapsed : Visibility.Visible;
        if (data is null) return;
        RefreshLanguage();
        notes = new(data.Notes); lasers = new(data.Lasers);
        bool sdvx = data.Layout=="sdvx";
        int count = sdvx ? 4 : data.Layout=="dp" ? 16 : 8;
        field.MaxWidth = labels.MaxWidth = count * (sdvx ? 86 : 48);
        for (int lane=0;lane<count;lane++) {
            var key = sdvx ? "ABCD"[lane].ToString() : lane is 0 or 15 ? "SC" : (lane<8 ? lane : lane-7).ToString();
            var label = new TextBlock { Text=key, FontSize=11, VerticalAlignment=VerticalAlignment.Center,
                HorizontalAlignment=HorizontalAlignment.Center, Foreground=Brush(206,213,224), Tag="data" };
            bool dark = sdvx ? lane is 1 or 2 : KeyColor(lane)==1;
            var column = new Rectangle { Fill=key=="SC" ? Brush(46,31,46) : dark ? Brush(23,28,37) : Brush(37,42,51) };
            lanes.ColumnDefinitions.Add(new()); labels.ColumnDefinitions.Add(new());
            SetColumn(column,lane); lanes.Children.Add(column); SetColumn(label,lane); labels.Children.Add(label);
        }
        if (IsLoaded) { Draw(true); timer.Start(); }
    }

    private static int KeyColor(int lane) => lane is 0 or 15 ? 2 : (lane<8 ? lane+1 : lane)%2;
    private void Box(double x, double y, double w, double h, Brush color, double opacity=1) {
        if (usedBoxes == boxes.Count) {
            var shape = new Rectangle();
            boxes.Add(shape); plots.Children.Add(shape);
        }
        var rect = boxes[usedBoxes++];
        Canvas.SetLeft(rect,x); Canvas.SetTop(rect,y);
        rect.Width=Math.Max(1,w); rect.Height=h; rect.Fill=color; rect.Opacity=opacity;
        rect.Visibility=Visibility.Visible;
    }
    private void Draw(bool force) {
        if (disposed || Timeline is not { } data || notes is null || lasers is null || !IsLoaded) return;
        var session = player.PlaybackSession;
        double time = session.Position.TotalSeconds;
        bool active = session.PlaybackState == MediaPlaybackState.Playing;
        int interval = active ? 16 : 80;
        if (timer.Interval.TotalMilliseconds != interval) timer.Interval=TimeSpan.FromMilliseconds(interval);
        if (playing!=active || muted!=player.IsMuted) {
            playing=active; muted=player.IsMuted; RefreshLanguage();
        }
        double duration=session.NaturalDuration.TotalSeconds;
        bool changed = seek.IsEnabled != (duration>0) || (duration>0 && seek.Maximum!=duration);
        if (!force && !changed && time == Position) return;
        syncing=true;
        try {
            if (changed) {
                seek.IsEnabled=play.IsEnabled=duration>0;
                seek.Maximum=duration>0 ? duration : 1;
            }
            seek.Value=time;
            if (force || changed || previousSecond!=(int)time) {
                previousSecond=(int)time;
                timecode.Text=$"{session.Position:m\\:ss} / {session.NaturalDuration:m\\:ss}";
            }
        } finally { syncing=false; }
        double width=field.ActualWidth, height=field.ActualHeight;
        if (width < 20 || height < 8) return;
        Position=time;
        bool sdvx=data.Layout=="sdvx";
        double key=width/lanes.ColumnDefinitions.Count, start=time-0.06, end=time+span;
        double Y(double at) => height - (at-time) * height/span;
        int index = tempoIndex;
        while (index>=0 && data.Tempos[index][0]>time) index--;
        while (index+1<data.Tempos.Length && data.Tempos[index+1][0]<=time) index++;
        if (index!=tempoIndex) { tempoIndex=index; bpm.Text=index<0 ? "" : $"{data.Tempos[index][1]:0.##} BPM"; }
        usedBoxes=usedLines=0;
        for (int bar=ChartTrack.LowerBound(data.Bars,start);bar<data.Bars.Length && data.Bars[bar]<=end;bar++)
            Box(0,Y(data.Bars[bar]),width,1,measure);
        var visible=notes.Visible(start,end);
        for (int pass=sdvx ? 1 : 0;pass>=0;pass--) {
            foreach (var note in visible) {
                int lane=(int)note[2]; bool fx=sdvx && lane>=4;
                if (note[1]<start || fx!=(pass==1)) continue;
                double left=(fx ? (lane-4)*2 : lane)*key+1, w=(fx ? 2 : 1)*key-3;
                double head=Math.Min(height,Y(note[0])), tail=Math.Max(-2,Y(note[1]));
                var color=colors[fx ? 3 : sdvx ? 0 : KeyColor(lane)];
                if (tail<head) {
                    Box(left,tail,w,head-tail,color,note[0]<=time ? 0.7 : 0.36);
                    Box(left,tail-1,w,2,color);
                }
                Box(left,head-4,w,fx ? 7 : 5,color);
            }
        }
        foreach (var segment in lasers.Visible(start,end)) {
            if (segment[1]<start) continue;
            if (usedLines == lines.Count) {
                var path = new Line { StrokeStartLineCap=PenLineCap.Round, StrokeEndLineCap=PenLineCap.Round };
                Canvas.SetZIndex(path,1);
                lines.Add(path); plots.Children.Add(path);
            }
            var line=lines[usedLines++];
            line.Stroke=colors[1+(int)segment[2]]; line.StrokeThickness=Math.Min(7,key*0.15);
            line.X1=4+(width-8)*segment[3]; line.Y1=Y(segment[0]);
            line.X2=4+(width-8)*segment[4]; line.Y2=Y(segment[1]);
            line.Visibility=Visibility.Visible;
        }
        for (int i=usedBoxes;i<boxes.Count;i++) boxes[i].Visibility=Visibility.Collapsed;
        for (int i=usedLines;i<lines.Count;i++) lines[i].Visibility=Visibility.Collapsed;
    }
    public void Dispose() { timer.Stop(); disposed=true; }
}

internal sealed class BmsChartPreview : Grid, IDisposable
{
    private readonly MediaPlayer player = new() { AutoPlay=false };
    private readonly TextBlock status = new() { Text=Tr("正在准备音频…"), TextWrapping=TextWrapping.Wrap, VerticalAlignment=VerticalAlignment.Center };
    private Backend? worker;
    private bool disposed;
    internal ChartPanel Chart { get; }
    internal MediaPlayer Player => player;

    public BmsChartPreview() {
        RowDefinitions.Add(new());
        RowDefinitions.Add(new() { Height=GridLength.Auto });
        Chart = new(player,playButton:true); Children.Add(Chart);
        SetRow(status,1); Children.Add(status);
    }
    internal async Task Load(string home, string path) {
        if (disposed || worker is not null) return;
        var args=new Dictionary<string,object> { ["path"]=path };
        try {
            worker = new Backend(home,background:true);
            var data = await worker.Request<ChartTimeline>("bms_chart_preview",args);
            if (disposed) return;
            Chart.SetData(data);
            var audio = await worker.Request<PreviewReply>("prepare_bms_preview",args);
            if (disposed) return;
            if (audio.Path is null) throw new IOException("预览未生成");
            player.Source=MediaSource.CreateFromUri(new Uri(audio.Path));
            status.Visibility=Visibility.Collapsed;
        } catch (Exception ex) {
            if (disposed) return;
            if (Chart.Timeline is null) { Chart.SetData(null,ex.Message); status.Text=""; }
            else status.Text=Tr(ex.Message);
        }
    }
    public void Dispose() {
        if (disposed) return;
        disposed = true;
        Chart.Dispose(); player.Source=null; player.Dispose();
        worker?.Dispose(); worker=null;
    }
}
