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
        Brush(230,237,255),Brush(68,123,255),Brush(255,53,86),Brush(255,149,37)
    ];
    private readonly SolidColorBrush[] laserColors = [Brush(33,223,255),Brush(255,64,195)];
    private readonly SolidColorBrush[] laneColors = [Brush(34,38,57),Brush(12,15,28),Brush(50,27,41)];
    private readonly SolidColorBrush white=Brush(255,255,255), silver=Brush(171,182,201), dark=Brush(12,16,25);
    private readonly MediaPlayer player;
    private readonly DispatcherTimer timer = new() { Interval = TimeSpan.FromMilliseconds(16) };
    private readonly Grid field = new() { Margin = new Thickness(8,0,8,0) };
    private readonly Canvas plots = new() { IsHitTestVisible=false };
    private readonly Grid labels = new() { Margin=new Thickness(8,0,8,0), VerticalAlignment=VerticalAlignment.Top, Height=21 };
    private readonly TextBlock bpm = new() { Tag="data",FontSize=12,VerticalAlignment=VerticalAlignment.Center,TextTrimming=TextTrimming.CharacterEllipsis };
    private readonly TextBlock readout = new() { Tag="data", FontSize=12, VerticalAlignment=VerticalAlignment.Center, TextTrimming=TextTrimming.CharacterEllipsis };
    private readonly TextBlock number = new() { Tag="data", FontSize=12, VerticalAlignment=VerticalAlignment.Center };
    private readonly Flyout flyout = new();
    private readonly Button settings = new() { Padding=new Thickness(6,1,6,2), MinHeight=25 };
    private readonly Button side = new() { Padding=new Thickness(5,1,5,2),MinHeight=25,MinWidth=0,FontSize=12 };
    internal ChartOptions? Options { get; private set; }
    internal ChartTuning Tuning { get; private set; } = new("sp");
    private readonly Dictionary<string,ChartTuning> preferences;
    private int[] columns=[], tones=[];
    private readonly int[] slots = new int[16];
    private double[] edges=[];
    private readonly TextBlock message = new() { VerticalAlignment=VerticalAlignment.Center, HorizontalAlignment=HorizontalAlignment.Center,
        TextWrapping=TextWrapping.Wrap, Margin=new Thickness(10) };
    private readonly List<Rectangle> boxes = new();
    private readonly List<Line> lines = new();
    private readonly List<Polygon> strips = new();
    private readonly Slider seek = new() { Minimum=0, Maximum=1, StepFrequency=0.01, IsThumbToolTipEnabled=false, IsEnabled=false };
    private readonly TextBlock timecode = new() { VerticalAlignment=VerticalAlignment.Center,FontSize=11 };
    private readonly Button play = new() { Padding=new Thickness(7,4,7,4) };
    private readonly Button mute = new() { Padding=new Thickness(7,4,7,4) };
    private ChartTrack? notes, lasers;
    private int usedBoxes,usedLines,usedStrips;
    private double tempo,scrollTempo;
    private bool disposed, syncing;
    private bool? playing, muted;
    private int previousSecond=-1;
    internal ComboBox? AudioRate { get; }
    internal Slider Seek => seek;
    internal double Position { get; private set; } = -1;
    internal ChartTimeline? Timeline { get; private set; }

    internal ChartPanel(MediaPlayer player, bool playButton=false, Dictionary<string,ChartTuning>? preferences=null) {
        this.player = player; this.preferences=preferences ?? new();
        RequestedTheme = ElementTheme.Dark;
        Background = Brush(16,21,31); CornerRadius = new CornerRadius(6);
        RowDefinitions.Add(new() { Height=new(34) });
        RowDefinitions.Add(new() { Height=new(1,GridUnitType.Star) });
        RowDefinitions.Add(new() { Height=new(24) });
        RowDefinitions.Add(new() { Height=new(38) });
        var header=new Grid { ColumnSpacing=5, Margin=new Thickness(7,0,7,0) };
        header.ColumnDefinitions.Add(new() { Width=GridLength.Auto });
        header.ColumnDefinitions.Add(new());
        header.ColumnDefinitions.Add(new() { Width=GridLength.Auto });
        var indicators = new StackPanel { Orientation=Orientation.Horizontal,Spacing=6 };
        indicators.Children.Add(readout); indicators.Children.Add(number);
        indicators.Children.Add(new FontIcon { Glyph="\uE713",FontSize=12 });
        settings.Content=indicators;
        settings.Flyout=flyout;
        flyout.Opening += (_,_)=>{
            if (!disposed && Timeline!=null) {
                CreateOptions();
                flyout.Content=new ScrollViewer { Content=Options, MaxHeight=Math.Max(100,XamlRoot.Size.Height-90),
                    VerticalScrollBarVisibility=ScrollBarVisibility.Auto,RequestedTheme=ElementTheme.Dark };
            }
        };
        flyout.Closed += (_,_)=>{ flyout.Content=null; Options=null; };
        side.Click += (_,_)=>{
            if (Timeline is null) return;
            Tuning.Side=Tuning.Side switch { "1P"=>Timeline.Layout=="dp" ? "DP" : "2P","DP"=>"2P",_=>"1P" };
            ChangeSettings(true);
        };
        header.Children.Add(side); SetColumn(bpm,1); header.Children.Add(bpm);
        SetColumn(settings,2); header.Children.Add(settings); Children.Add(header);
        field.Children.Add(plots);
        SetRow(field,1); Children.Add(field);
        SetRow(labels,2); Children.Add(labels);
        SetRowSpan(message,3); Children.Add(message);
        SizeChanged += (_,_)=>{
            bool compact=ActualWidth<280;
            readout.Visibility=compact ? Visibility.Collapsed : Visibility.Visible;
            timecode.Visibility=ActualWidth<(playButton ? 365 : 200) ? Visibility.Collapsed : Visibility.Visible;
            Draw(true);
        };
        // The system media controls hide their timeline at compact heights.
        var transport = new Grid { Margin=new Thickness(8,0,8,3), ColumnSpacing=8 };
        transport.ColumnDefinitions.Add(new() { Width=GridLength.Auto });
        transport.ColumnDefinitions.Add(new() { Width=new(1,GridUnitType.Star) });
        transport.ColumnDefinitions.Add(new() { Width=GridLength.Auto });
        transport.ColumnDefinitions.Add(new() { Width=GridLength.Auto });
        if (playButton) {
            AudioRate=AudioRates.Picker(player);
            transport.ColumnDefinitions.Add(new() { Width=GridLength.Auto });
            transport.Children.Add(play); SetColumn(AudioRate,4); transport.Children.Add(AudioRate);
        }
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
        if (Timeline is not null) AutomationProperties.SetName(this,$"{Tr("谱面预览")} · {Timeline.Layout.ToUpperInvariant()} · {Tr("音符")} {Timeline.Notes.Length}");
        AutomationProperties.SetName(settings,Tr("谱面设置")); ToolTipService.SetToolTip(settings,Tr("谱面设置"));
        AutomationProperties.SetName(side,Tr("侧别")); ToolTipService.SetToolTip(side,Tr("侧别"));
        AutomationProperties.SetName(seek,Tr("播放进度"));
        if (AudioRate is not null) AudioRates.Localize(AudioRate);
        SetIcon(play,playing==true ? Symbol.Pause : Symbol.Play,Tr(playing==true ? "暂停" : "播放"));
        SetIcon(mute,muted==true ? Symbol.Mute : Symbol.Volume,Tr(muted==true ? "取消静音" : "静音"));
    }
    private static void SetIcon(Button button, Symbol icon, string text) {
        button.Content=new SymbolIcon(icon);
        ToolTipService.SetToolTip(button,text); AutomationProperties.SetName(button,text);
    }
    internal void ShowSettings() => flyout.ShowAt(settings);
    internal void CloseSettings() => flyout.Hide();
    private ChartOptions CreateOptions() {
        if (Timeline is not { } data) throw new InvalidOperationException();
        Options=new(data,Tuning,tempo>0 ? tempo : data.Clock[0][2],ChangeSettings);
        return Options;
    }
    private void ChangeSettings(bool lanes) {
        if (disposed || Timeline is not { } data) return;
        if (Options is not null) Tuning=Options.Value;
        preferences[data.Layout]=Tuning;
        if (lanes) BuildLanes(data);
        Draw(true);
    }
    internal void SetData(ChartTimeline? data, string? error = null) {
        if (disposed) return;
        flyout.Hide(); Options=null;
        timer.Stop(); Timeline=data; Position=-1; tempo=0; bpm.Text=readout.Text=number.Text="";
        plots.Children.Clear(); boxes.Clear(); lines.Clear(); strips.Clear();
        labels.Children.Clear(); labels.ColumnDefinitions.Clear();
        notes=lasers=null;
        message.Text=error is null ? Tr("正在读取谱面…") : Tr(error);
        settings.Visibility=field.Visibility=data is null ? Visibility.Collapsed : Visibility.Visible;
        message.Visibility=data is null ? Visibility.Visible : Visibility.Collapsed;
        side.Visibility=data is null || data.Sdvx ? Visibility.Collapsed : Visibility.Visible;
        if (data is null) return;
        Tuning=preferences.GetValueOrDefault(data.Layout) ?? new(data.Layout);
        Tuning.Anchor=null;
        RefreshLanguage();
        notes=new(data.Notes); lasers=new(data.Lasers);
        BuildLanes(data);
        if (IsLoaded) { Draw(true); timer.Start(); }
    }
    private void BuildLanes(ChartTimeline data) {
        labels.Children.Clear(); labels.ColumnDefinitions.Clear();
        side.Content=Tuning.Side;
        columns=Tuning.Columns(); tones=new int[columns.Length]; edges=new double[columns.Length+1];
        Array.Fill(slots,-1);
        double total=0;
        for (int index=0;index<columns.Length;index++) {
            int lane=columns[index]; slots[lane]=index;
            bool scratch=!data.Sdvx && lane is 0 or 15;
            int tone=tones[index]=data.Sdvx ? 0 : scratch ? 2 : (index+(columns[0]==0 && index<8 ? 1 : 0))%2;
            double size=scratch ? 1.65 : tone==1 ? .82 : 1;
            edges[index+1]=total+=size;
            var key=data.Sdvx ? "ABCD"[lane].ToString() : scratch ? "SC" : (lane<8 ? lane : lane-7).ToString();
            var label=new TextBlock { Text=key,FontSize=11,VerticalAlignment=VerticalAlignment.Center,
                HorizontalAlignment=HorizontalAlignment.Center,Foreground=white,Tag="data" };
            labels.ColumnDefinitions.Add(new() { Width=new(size,GridUnitType.Star) });
            SetColumn(label,index); labels.Children.Add(label);
        }
        for (int i=1;i<edges.Length;i++) edges[i]/=total;
        field.MaxWidth=labels.MaxWidth=data.Sdvx ? 470 : columns.Length*50;
    }

    private void Box(double x, double y, double w, double h, Brush color, double opacity=1,int z=0) {
        if (usedBoxes == boxes.Count) {
            var shape = new Rectangle();
            boxes.Add(shape); plots.Children.Add(shape);
        }
        var rect = boxes[usedBoxes++];
        Canvas.SetLeft(rect,x); Canvas.SetTop(rect,y);
        rect.Width=Math.Max(1,w); rect.Height=h; rect.Fill=color; rect.Opacity=opacity;
        Canvas.SetZIndex(rect,z); rect.Visibility=Visibility.Visible;
    }
    private void Strip(double a,double b,double c,double d,double top,double bottom,Brush fill,double opacity=1) {
        if (usedStrips==strips.Count) {
            var shape=new Polygon { Points=new PointCollection { new(),new(),new(),new() } };
            strips.Add(shape); plots.Children.Add(shape);
        }
        var poly=strips[usedStrips++];
        poly.Points[0]=new(a,top); poly.Points[1]=new(b,top);
        poly.Points[2]=new(d,bottom); poly.Points[3]=new(c,bottom);
        poly.Fill=fill; poly.Opacity=opacity; poly.Visibility=Visibility.Visible;
    }
    private void Laser(double x1,double y1,double x2,double y2,double width,Brush color,double opacity=1) {
        if (usedLines==lines.Count) {
            var path=new Line { StrokeStartLineCap=PenLineCap.Round,StrokeEndLineCap=PenLineCap.Round };
            Canvas.SetZIndex(path,2); lines.Add(path); plots.Children.Add(path);
        }
        var line=lines[usedLines++];
        line.Stroke=color; line.StrokeThickness=width; line.Opacity=opacity;
        line.X1=x1; line.Y1=y1; line.X2=x2; line.Y2=y2; line.Visibility=Visibility.Visible;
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
        bool sdvx=data.Sdvx;
        var clock=data.Segment(time);
        double current=clock[2], scroll=clock[3]*60;
        if (force || tempo!=current || scroll!=scrollTempo) {
            tempo=current; scrollTempo=scroll;
            bpm.Text=$"{tempo:0.##} BPM";
            string mode=Tuning.Mode switch { SpeedMode.NHS=>"NHS", SpeedMode.FHS=>"FHS",SpeedMode.Classic=>"CLASSIC",_=>"HS" };
            readout.Text=Tuning.Mode==SpeedMode.NHS ? $"NHS {Tuning.Level}" : $"{mode} {Tuning.Speed(data):0.00}";
            number.Foreground=sdvx ? laserColors[0] : Brush(100,237,136);
            double value=Tuning.Readout(data,sdvx ? scroll : current);
            number.Text=scroll==0 ? "STOP" : sdvx ? $"LS {value:0.00}" : $"{value:0}";
            Options?.SetTempo(current);
        }
        double cursor=height*(1-Tuning.Covers[2]/1000d);
        double top=Tuning.Covers[0]*height/1000, bottom=cursor-Tuning.Covers[1]*height/1000;
        double span=(sdvx ? 8 : 174000d/36000)/Tuning.Speed(data);
        double beat=data.Beat(time),start=Math.Max(0,time-.065),end=data.Seconds(beat+span);
        double Y(double at)=>cursor-height*(data.Beat(at)-beat)/span;
        double X(double x,double y)=>sdvx ? width/2+(x-width/2)*(1-.53*(cursor-y)/height) : x;
        double Edge(int i)=>4+(width-8)*edges[i];
        void Band(double a,double b,double y1,double y2,Brush color,double opacity=1,int z=0) {
            if (y2<=y1) return;
            if (!sdvx) Box(a,y1,b-a,y2-y1,color,opacity,z);
            else Strip(X(a,y1),X(b,y1),X(a,y2),X(b,y2),y1,y2,color,opacity);
        }
        usedBoxes=usedLines=usedStrips=0;
        if (force || labels.RenderTransform is null) labels.RenderTransform=new TranslateTransform { Y=cursor-height };
        for (int i=0;i<columns.Length;i++) {
            Band(Edge(i),Edge(i+1),0,cursor,laneColors[sdvx && i is 1 or 2 ? 1 : tones[i]]);
            if (i>0) Band(Edge(i)-.5,Edge(i)+.5,0,cursor,white,.17);
        }
        for (int side=0;side<2;side++) {
            double x=side==0 ? 0 : width-4;
            Band(x,x+4,0,cursor,sdvx ? laserColors[side] : silver,.86);
            Band(x+1,x+2,0,cursor,white,.7);
        }
        for (int bar=ChartTrack.LowerBound(data.Bars,time);bar<data.Bars.Length && data.Bars[bar]<=end;bar++) {
            double y=Y(data.Bars[bar]);
            Band(4,width-4,y,y+1,white,.45);
        }
        int pressed=0;
        double size=Math.Clamp(height*.016,3.5,9);
        void Cap(double a,double b,double y,double h,Brush color) {
            double left=X(a,y), w=X(b,y)-left;
            Box(left,y-h/2,w,h,color,1,1);
            Box(left,y-h/2,w,1,white,.88,1);
            Box(left,y+h*.25,w,h*.25,dark,.4,1);
        }
        var visible=notes.Visible(start,end);
        for (int pass=sdvx ? 1 : 0;pass>=0;pass--) {
            foreach (var note in visible) {
                int lane=(int)note[2]; bool fx=sdvx && lane>=4;
                if (note[1]<start || fx!=(pass==1)) continue;
                int col=fx ? (lane-4)*2 : slots[lane];
                if (col<0) continue;
                if (note[0]<=time) pressed|=(fx ? 3 : 1)<<col;
                double head=Math.Min(cursor,Y(note[0])),tail=Y(note[1]);
                if (head<top-size || tail>bottom+size) continue;
                double a=Edge(col)+.7,b=Edge(col+(fx ? 2 : 1))-.7,h=fx ? size*1.3 : size;
                var color=colors[fx ? 3 : tones[col]];
                if (note[1]>note[0]) {
                    double u=Math.Max(-size,tail);
                    Band(a,b,u,head,color,note[0]<=time ? .78 : .47);
                    Band(a,a+1.5,u,head,color); Band(b-1.5,b,u,head,color);
                    if (tail>-size) Cap(a,b,tail,h,color);
                }
                Cap(a,b,head,h,color);
            }
        }
        foreach (var segment in lasers.Visible(start,end)) {
            if (segment[1]<time) continue;
            double a=Y(segment[0]),b=Y(segment[1]);
            if (a<top-6 || b>bottom+6) continue;
            double Point(double y,double raw) {
                double p=a==b ? raw : segment[3]+(segment[4]-segment[3])*(y-a)/(b-a);
                return X(8+(width-16)*p,y);
            }
            double u=Math.Min(cursor,a),v=Math.Max(-10,b),x1=Point(u,segment[3]),x2=Point(v,segment[4]);
            var color=laserColors[(int)segment[2]];
            double w=Math.Min(13,width*.034);
            Laser(x1,u,x2,v,w*1.9,color,.32); Laser(x1,u,x2,v,w,color,.94); Laser(x1,u,x2,v,w*.24,white,.84);
        }
        var marker=sdvx ? laserColors[0] : colors[2];
        if (columns.Length==16) Box(width/2-1,0,2,cursor,silver,1,3);
        if (top>0) {
            Box(0,0,width,top,dark,1,3);
            Box(X(4,top),top-2,X(width-4,top)-X(4,top),2,marker,1,3);
        }
        if (bottom<cursor) {
            Box(0,bottom,width,cursor-bottom,dark,1,3);
            Box(X(4,bottom),bottom,X(width-4,bottom)-X(4,bottom),2,marker,1,3);
        }
        if (cursor<height) Box(0,cursor,width,height-cursor,dark,1,3);
        for (int i=0;i<columns.Length;i++) {
            bool down=(pressed&(1<<i))!=0;
            if (down) Box(Edge(i),cursor-12,Edge(i+1)-Edge(i),12,colors[tones[i]],.38,4);
            var text=(TextBlock)labels.Children[i];
            text.Foreground=down ? colors[tones[i]] : white;
        }
        Box(0,cursor-4,width,4,marker,.37,4);
        Box(0,cursor-2,width,2,marker,1,4);
        Box(0,cursor-1,width,1,white,.8,4);
        for (int i=usedBoxes;i<boxes.Count;i++) boxes[i].Visibility=Visibility.Collapsed;
        for (int i=usedStrips;i<strips.Count;i++) strips[i].Visibility=Visibility.Collapsed;
        for (int i=usedLines;i<lines.Count;i++) lines[i].Visibility=Visibility.Collapsed;
    }
    public void Dispose() { timer.Stop(); disposed=true; flyout.Hide(); Options=null; }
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
        player.MediaOpened += (_,_) => DispatcherQueue.TryEnqueue(() => {
            if (!disposed) player.PlaybackSession.PlaybackRate=AudioRates.Selected(Chart.AudioRate!);
        });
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
