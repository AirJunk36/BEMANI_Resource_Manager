using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;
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

// Only the chart follows the display refresh. Publishing the playback clock to
// the whole window would invalidate the settings panel on every frame.
internal sealed partial class ChartPanel : Grid, IDisposable
{
    private static SolidColorBrush Brush(byte r, byte g, byte b, byte alpha=255) =>
        new(Color.FromArgb(alpha,r,g,b));
    private readonly SolidColorBrush[] colors = [
        Brush(230,237,255),Brush(68,123,255),Brush(255,53,86),Brush(255,149,37)
    ];
    private readonly SolidColorBrush white=Brush(255,255,255), cyan=Brush(33,223,255), green=Brush(100,237,136);
    private readonly MediaPlayer player;
    private readonly DispatcherTimer idle = new() { Interval = TimeSpan.FromMilliseconds(80) };
    private readonly ChartSurface surface = new();
    private readonly MatrixTransform camera = new();
    private readonly Grid portrait = new();
    private Backend? skinWorker;
    private readonly ScrollViewer sidebar=new() { VerticalScrollBarVisibility=ScrollBarVisibility.Auto,
        Visibility=Visibility.Collapsed,Padding=new Thickness(13,10,15,12),Width=244,
        Background=Brush(31,34,43) };
    private readonly SdvxStage stage;
    private readonly CheckBox? audioFX;
    private readonly Action? closePreview;
    private readonly Action<ChartOptions?,bool>? dockBelow;
    private readonly Button back = new() { Content=new FontIcon { Glyph="\uE72B",FontSize=12 }, Padding=new Thickness(6,1,6,2),MinHeight=25 };
    private bool folded;
    internal bool SidebarVisible => sidebar.Visibility==Visibility.Visible;
    internal bool StageReady => stage.Picture.Source is not null;
    private readonly Grid highway = new();
    private readonly Image image = new() { Stretch=Stretch.Fill,IsHitTestVisible=false };
    private readonly TranslateTransform labelOffset = new();
    private int pressedKeys;
    private bool rendering;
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
    private readonly Slider seek = new() { Minimum=0, Maximum=1, StepFrequency=0.01, IsThumbToolTipEnabled=false, IsEnabled=false };
    private readonly TextBlock timecode = new() { VerticalAlignment=VerticalAlignment.Center,FontSize=11 };
    private readonly Button play = new() { Padding=new Thickness(7,4,7,4) };
    private readonly Button mute = new() { Padding=new Thickness(7,4,7,4) };
    private ChartTrack? notes, lasers;
    private double tempo,scrollTempo;
    private bool disposed, syncing;
    private bool? playing, muted;
    private int previousSecond=-1;
    internal ComboBox? AudioRate { get; }
    internal Slider Seek => seek;
    internal double Position { get; private set; } = -1;
    internal double ScenePosition { get; private set; } = -1;
    internal ChartTimeline? Timeline { get; private set; }

    internal ChartPanel(MediaPlayer player, bool playButton=false, Dictionary<string,ChartTuning>? preferences=null,string? home=null,CheckBox? audioFX=null,Action? closePreview=null,Action<ChartOptions?,bool>? dockBelow=null) {
        this.player = player; this.preferences=preferences ?? new();
        this.audioFX=audioFX;
        this.closePreview=closePreview;
        this.dockBelow=dockBelow;
        stage=new(home,StageChanged,()=>Draw(false));
        ColumnDefinitions.Add(new());
        ColumnDefinitions.Add(new() { Width=GridLength.Auto });
        SetColumn(sidebar,1); SetRowSpan(sidebar,3); Children.Add(sidebar);
        RequestedTheme = ElementTheme.Dark;
        Background = Brush(16,21,31); CornerRadius = new CornerRadius(6);
        RowDefinitions.Add(new() { Height=new(34) });
        RowDefinitions.Add(new() { Height=new(1,GridUnitType.Star) });
        RowDefinitions.Add(new() { Height=new(24) });
        RowDefinitions.Add(new() { Height=new(playButton ? 38 : 0) });
        var header=new Grid { ColumnSpacing=5, Margin=new Thickness(7,0,7,0) };
        header.ColumnDefinitions.Add(new() { Width=GridLength.Auto });
        header.ColumnDefinitions.Add(new());
        header.ColumnDefinitions.Add(new() { Width=GridLength.Auto });
        var indicators = new StackPanel { Orientation=Orientation.Horizontal,Spacing=6 };
        indicators.Children.Add(readout); indicators.Children.Add(number);
        indicators.Children.Add(new FontIcon { Glyph="\uE713",FontSize=12 });
        settings.Content=indicators;
        indicators.Children.Insert(0,stage.Status);
        settings.Click+=(_,_)=>{
            if (DockBelow ? !folded : SidebarVisible) CloseSettings();
            else ShowSettings();
        };
        flyout.Opening += (_,_)=>{
            if (!disposed && Timeline!=null) {
                CreateOptions();
                flyout.Content=new ScrollViewer { Content=Options, MaxHeight=Math.Max(100,XamlRoot.Size.Height-90),
                    VerticalScrollBarVisibility=ScrollBarVisibility.Auto,RequestedTheme=ElementTheme.Dark };
            }
        };
        flyout.Closed += (_,_)=>{ flyout.Content=null; if (!SidebarVisible && !DockBelow) Options=null; };
        side.Click += (_,_)=>{
            if (Timeline is null) return;
            string next=Tuning.Side switch { "1P"=>Timeline.Layout=="dp" ? "DP" : "2P","DP"=>"2P",_=>"1P" };
            if (Options is {} options) options.SideChoice.SelectedItem=next;
            else { Tuning.Side=next; ChangeSettings(true); }
        };
        var navigation = new StackPanel { Orientation=Orientation.Horizontal,Spacing=4 };
        back.Click+=(_,_)=>closePreview?.Invoke();
        navigation.Children.Add(back); navigation.Children.Add(side);
        header.Children.Add(navigation); SetColumn(bpm,1); header.Children.Add(bpm);
        SetColumn(settings,2); header.Children.Add(settings);
        header.ColumnDefinitions.Add(new() { Width=GridLength.Auto });
        SetColumn(movieButton,3); header.Children.Add(movieButton); Children.Add(header);
        plots.Children.Add(image);
        field.Children.Add(plots);
        labels.RenderTransform=labelOffset;
        highway.RowDefinitions.Add(new());
        highway.RowDefinitions.Add(new() { Height=new(24) });
        highway.RenderTransform=camera;
        highway.Children.Add(field);
        SetRow(labels,1); highway.Children.Add(labels);
        portrait.Children.Add(stage.Picture); portrait.Children.Add(stage.Overlay); portrait.Children.Add(highway);
        portrait.Children.Add(stage.Impacts); portrait.Children.Add(stage.Front);
        portrait.Children.Add(stage.Foreground); portrait.Children.Add(stage.Hints); portrait.Children.Add(stage.Transition);
        portrait.Children.Add(iidxView);
        SetRow(portrait,1); SetRowSpan(portrait,2); Children.Add(portrait);
        highway.SizeChanged+=(_,_)=>UpdateWidth();
        SetRowSpan(message,3); Children.Add(message);
        SizeChanged += (_,_)=>{
            SidebarLayout();
            bool compact=ActualWidth-(SidebarVisible ? sidebar.Width : 0)<226;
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
        if (!playButton) {
            transport.Visibility=Visibility.Collapsed;
            IidxChanged+=()=>{
                bool show=IidxReady && !offline;
                transport.Visibility=show ? Visibility.Visible : Visibility.Collapsed;
                RowDefinitions[3].Height=new(show ? 38 : 0);
            };
        }
        play.Click += (_,_) => {
            if (Transitioning) PauseTransition(!TransitionPaused);
            else if (player.PlaybackSession.PlaybackState==MediaPlaybackState.Playing) player.Pause();
            else if (player.Source is not null) player.Play();
        };
        mute.Click += (_,_) => { player.IsMuted=!player.IsMuted; Draw(true); };
        seek.ValueChanged += (_,args) => {
            if (!syncing && !disposed && player.Source is not null) {
                CancelTransition();
                player.PlaybackSession.Position=TimeSpan.FromSeconds(args.NewValue);
            }
        };
        field.SizeChanged += (_,_) => {
            AlignChartClip();
            Draw(true);
        };
        idle.Tick += (_,_) => Draw(false);
        Loaded += (_,_) => Draw(true);
        Unloaded += (_,_) => StopClock();
        SetData(null);
    }
    private void AlignChartClip() => plots.Clip=Timeline?.Sdvx==true ? null :
        new RectangleGeometry { Rect=new(0,0,field.ActualWidth,field.ActualHeight) };

    internal void RefreshLanguage() {
        if (Timeline is not null) AutomationProperties.SetName(this,$"{Tr("谱面预览")} · {Timeline.Layout.ToUpperInvariant()} · {Tr("音符")} {Timeline.Notes.Length}");
        RefreshSettingsLabel();
        AutomationProperties.SetName(side,Tr("侧别")); ToolTipService.SetToolTip(side,Tr("侧别"));
        AutomationProperties.SetName(back,Tr("关闭谱面预览")); ToolTipService.SetToolTip(back,Tr("关闭谱面预览"));
        AutomationProperties.SetName(seek,Tr("播放进度"));
        AutomationProperties.SetName(movieButton,Tr("导出谱面预览…")); ToolTipService.SetToolTip(movieButton,Tr("导出谱面预览…"));
        if (AudioRate is not null) AudioRates.Localize(AudioRate);
        SetIcon(play,playing==true ? Symbol.Pause : Symbol.Play,Tr(playing==true ? "暂停" : "播放"));
        SetIcon(mute,muted==true ? Symbol.Mute : Symbol.Volume,Tr(muted==true ? "取消静音" : "静音"));
    }
    private static void SetIcon(Button button, Symbol icon, string text) {
        button.Content=new SymbolIcon(icon);
        ToolTipService.SetToolTip(button,text); AutomationProperties.SetName(button,text);
    }
    private void RefreshSettingsLabel() {
        string label=Tr(DockBelow ? (folded ? "展开设置" : "收起设置") : "谱面设置");
        AutomationProperties.SetName(settings,label);
        ToolTipService.SetToolTip(settings,label);
    }
    private bool DockBelow => !offline && Timeline is { Sdvx:false } && dockBelow is not null;
    private bool CanDock => !offline && Timeline?.Sdvx==true && ActualWidth>=466;
    internal void ShowSettings() {
        if (DockBelow) {
            folded=false;
            if (Options is null) dockBelow!(CreateOptions(),false);
            RefreshSettingsLabel();
        } else if (CanDock) { folded=false; SidebarLayout(); }
        else flyout.ShowAt(settings);
    }
    internal void CloseSettings() {
        flyout.Hide();
        if (DockBelow) {
            folded=true;
            dockBelow!(null,true); Options=null;
            RefreshSettingsLabel();
        } else if (SidebarVisible) { folded=true; SidebarLayout(); }
    }
    private void ClearOptions() {
        flyout.Hide();
        if (DockBelow) dockBelow!(null,false);
        sidebar.Content=null;
        sidebar.Visibility=Visibility.Collapsed;
        Options=null;
    }
    private void SidebarLayout() {
        bool visible=CanDock && !folded;
        if (visible && !SidebarVisible) {
            flyout.Hide();
            sidebar.Visibility=Visibility.Visible;
            sidebar.Content=CreateOptions();
        } else if (!visible && SidebarVisible) {
            sidebar.Content=null;
            Options=null;
            sidebar.Visibility=Visibility.Collapsed;
        }
        SizePortrait();
    }
    private void SizePortrait() {
        AlignChartClip();
        if (Timeline?.Sdvx!=true) {
            portrait.Width=portrait.Height=double.NaN;
            portrait.Clip=null;
            highway.Margin=new(0);
            highway.RowDefinitions[1].Height=new(24); labels.Visibility=Visibility.Visible;
            return;
        }
        double w=Math.Max(1,ActualWidth-(SidebarVisible ? sidebar.Width : 0));
        double h=Math.Max(1,Math.Min(ActualHeight-34,w*16/9));
        w=h*9/16;
        if (portrait.Width!=w || portrait.Height!=h) {
            portrait.Width=w; portrait.Height=h;
            portrait.Clip=new RectangleGeometry { Rect=new(0,0,w,h) };
        }
        stage.Arrange(w,h,Tuning);
        var (rail,lane)=SdvxCameraView.Bounds(h,Tuning.TrackPosition,Tuning.TrackLength);
        double horizon=rail-lane;
        double keyHeight=stage.HasDeck ? 0 : Math.Min(24,h-rail);
        double reserve=h-rail-keyHeight;
        if (highway.Margin.Bottom!=reserve || highway.Margin.Top!=horizon)
            highway.Margin=new Thickness(0,horizon,0,reserve);
        if (highway.RowDefinitions[1].Height.Value!=keyHeight) highway.RowDefinitions[1].Height=new(keyHeight);
        labels.Visibility=stage.HasDeck ? Visibility.Collapsed : Visibility.Visible;
        UpdateWidth();
    }
    private void StageChanged() {
        Options?.SetRates(stage.Rates);
        Options?.SetProfile(stage.ProfileAtlas);
        if (Timeline?.Sdvx==true) stage.ConfigureRun(Timeline,Tuning,skinWorker);
        SizePortrait(); Draw(true);
    }
    private void ConfigureStage(ChartTimeline data) {
        stage.Configure(data.Stage,Tuning,skinWorker);
        stage.ConfigureRun(data,Tuning,skinWorker);
        SizePortrait();
    }
    private ChartOptions CreateOptions() {
        if (Timeline is not { } data) throw new InvalidOperationException();
        Options=new(data,Tuning,tempo>0 ? tempo : data.Clock[0][2],ChangeSettings,audioFX,closePreview);
        Options.SetIidxPosition(iidx?.CanPosition==true);
        Options.SetRates(stage.Rates);
        Options.SetProfile(stage.ProfileAtlas);
        return Options;
    }
    private void ChangeSettings(bool lanes) {
        if (disposed || Timeline is not { } data) return;
        if (Options is not null) Tuning=Options.Value;
        preferences[data.Layout]=Tuning;
        SyncLoopMode();
        if (data.Sdvx) {
            ConfigureStage(data);
            JudgmentChanged?.Invoke();
        }
        if (lanes) BuildLanes(data);
        if (!data.Sdvx) ConfigureIidx(data);
        Draw(true);
    }
    internal void SetData(ChartTimeline? data, string? error = null,Backend? skinCore=null) {
        if (disposed) return;
        exportJob?.Cancel();
        movieButton.Visibility=data is not null && !offline ? Visibility.Visible : Visibility.Collapsed;
        skinWorker=skinCore;
        ClearOptions();
        stage.Clear();
        ClearIidx();
        resultClip=null; audioEnded=false;
        StopClock(); Timeline=data; ScenePosition=Position=-1; tempo=0; bpm.Text=readout.Text=number.Text="";
        image.Source=null; surface.Dispose();
        labels.Children.Clear(); labels.ColumnDefinitions.Clear();
        notes=lasers=null;
        message.Text=error is null ? Tr("正在读取谱面…") : Tr(error);
        settings.Visibility=field.Visibility=data is null ? Visibility.Collapsed : Visibility.Visible;
        message.Visibility=data is null ? Visibility.Visible : Visibility.Collapsed;
        side.Visibility=data is null || data.Sdvx ? Visibility.Collapsed : Visibility.Visible;
        back.Visibility=DockBelow ? Visibility.Visible : Visibility.Collapsed;
        SizePortrait();
        if (data is null) { SyncLoopMode(); return; }
        Tuning=preferences.GetValueOrDefault(data.Layout) ?? new(data.Layout);
        if (!offline) Tuning.Anchor=null;
        if (data.Sdvx) Tuning.MatchStage(data.Stage);
        else if (Tuning.IidxSource!=data.Iidx?.Audio) Tuning.IidxSlot=null;
        SyncLoopMode();
        RefreshLanguage();
        notes=new(data.Notes); lasers=new(data.Lasers);
        BuildLanes(data);
        if (DockBelow) {
            if (folded) CloseSettings();
            else ShowSettings();
        }
        SidebarLayout();
        if (data.Sdvx) ConfigureStage(data);
        else ConfigureIidx(data);
        if (IsLoaded) Draw(true);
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
        UpdateWidth();
    }
    private void UpdateWidth() {
        double lane=SdvxCameraView.WidthRatio*(stage.Skin?["lane"] is null ? 544d/768 : 1);
        double limit=Timeline?.Sdvx==true ? Math.Max(52,portrait.Width*lane) : columns.Length*50;
        if (field.MaxWidth!=limit) field.MaxWidth=labels.MaxWidth=limit;
    }

    // Native looping rewinds the audio before MediaEnded can display an
    // outro. Keep it for normal playback and take over only for SDVX clips.
    internal bool ManualLoop { get; private set; }
    internal event Action? LoopModeChanged;
    internal event Action? JudgmentChanged;
    internal SdvxRunKey? AudioRun {
        get {
            var key=SdvxRunKey.For("",Tuning.Display,Tuning.RunSeed,stage.Rates);
            return key.CanMiss ? key : null;
        }
    }
    private void SyncLoopMode() {
        bool manual=Timeline?.Sdvx==true && (Tuning.Display.Ready || Tuning.Display.Ending);
        if (manual==ManualLoop) return;
        ManualLoop=manual;
        LoopModeChanged?.Invoke();
    }
    internal bool Transitioning => stage.Transitioning;
    internal bool TransitionPaused => stage.TransitionPaused;
    private Task<bool>? resultClip;
    private bool audioEnded;
    private double tailStart;
    internal void PauseTransition(bool value) {
        if (TransitionPaused==value) return;
        stage.PauseTransition(value);
        if (stage.Ending && !audioEnded) {
            if (value) player.Pause(); else player.Play();
        }
    }
    internal void CancelTransition() {
        stage.CancelTransition();
        resultClip=null;
        audioEnded=false;
    }
    internal Task<bool> ShowEnding() {
        if (!audioEnded) tailStart=stage.Ending ? stage.TransitionTime : 0;
        audioEnded=true;
        if (resultClip!=null) return resultClip;
        if (disposed || Transitioning || Timeline is not { Sdvx:true } chart || !Tuning.Display.Ending)
            return Task.FromResult(!Transitioning);
        return resultClip=stage.ShowTransition(player,chart,Tuning,player.PlaybackSession.NaturalDuration.TotalSeconds);
    }
    internal async Task PlayFromStart(bool restart=false) {
        var source=player.Source;
        if (source is null || disposed || Transitioning) return;
        var session=player.PlaybackSession;
        if (!restart && session.PlaybackState==MediaPlaybackState.Playing) return;
        var start=Timeline;
        bool rewind=restart || (ManualLoop && session.NaturalDuration>TimeSpan.Zero && session.Position>=session.NaturalDuration);
        audioEnded=false;
        if (rewind) { resultClip=null; session.Position=TimeSpan.Zero; }
        if (start?.Sdvx==true && Tuning.Display.Ready && (rewind || session.Position.TotalSeconds<.05)) {
            if (!await stage.ShowTransition(player)) return;
        }
        if (!disposed && Timeline==start && player.Source==source) player.Play();
    }

    private void OnRendering(object? sender, object args) => Draw(false);

    private void StopClock() {
        if (rendering) CompositionTarget.Rendering-=OnRendering;
        rendering=false;
        idle.Stop();
    }

    private void Draw(bool force) {
        if (offline || disposed || Timeline is not { } data || notes is null || lasers is null || !IsLoaded) return;
        var session = player.PlaybackSession;
        double time = audioEnded && stage.Ending ? session.NaturalDuration.TotalSeconds : session.Position.TotalSeconds;
        if (data.Sdvx && data.Play_end>0 && !Transitioning && !audioEnded) {
            if (time<data.Play_end-.05) resultClip=null;
            // The waveform can have a long tail. Keep playing it underneath
            // the result, and let MediaEnded await this same task for looping.
            if (time>=data.Play_end && Tuning.Display.Ending && resultClip==null &&
                session.PlaybackState==MediaPlaybackState.Playing)
                resultClip=stage.ShowTransition(player,data,Tuning,time);
        }
        double intro=stage.IntroRemaining;
        bool scrolling = (intro>0 || stage.Ending) && !TransitionPaused;
        bool active = session.PlaybackState == MediaPlaybackState.Playing || scrolling;
        if (rendering!=active) {
            StopClock();
            if (active) { CompositionTarget.Rendering+=OnRendering; rendering=true; }
        }
        if (!active && !idle.IsEnabled) idle.Start();
        bool showPause=Transitioning ? !TransitionPaused : active;
        if (playing!=showPause || muted!=player.IsMuted) {
            playing=showPause; muted=player.IsMuted; RefreshLanguage();
        }
        double duration=session.NaturalDuration.TotalSeconds;
        bool changed = seek.IsEnabled != (duration>0) || (duration>0 && seek.Maximum!=duration);
        if (!force && !changed && time == Position && !scrolling) return;
        syncing=true;
        try {
            if (changed) {
                seek.IsEnabled=play.IsEnabled=duration>0;
                seek.Maximum=duration>0 ? duration : 1;
            }
            if (force || changed || Math.Abs(seek.Value-time)>.025) seek.Value=time;
            if (force || changed || previousSecond!=(int)time) {
                previousSecond=(int)time;
                timecode.Text=$"{session.Position:m\\:ss} / {session.NaturalDuration:m\\:ss}";
            }
        } finally { syncing=false; }
        double sceneTime=audioEnded && stage.Ending
            ? time+Math.Max(0,stage.TransitionTime-tailStart)*session.PlaybackRate : time;
        DrawFrame(data,force,time,sceneTime,intro,duration,XamlRoot?.RasterizationScale ?? 1);
    }

    private void DrawFrame(ChartTimeline data,bool force,double time,double sceneTime,double intro,double duration,double scale) {
        if (notes is null || lasers is null) return;
        double width=field.ActualWidth, height=field.ActualHeight;
        if (width < 20 || height < 8) return;
        Position=time; ScenePosition=sceneTime;
        bool sdvx=data.Sdvx;
        var clock=data.Segment(time);
        double current=clock[2], scroll=clock[3]*60;
        if (force || tempo!=current || scroll!=scrollTempo) {
            tempo=current; scrollTempo=scroll;
            bpm.Text=$"{tempo:0.##} BPM";
            string mode=Tuning.Mode switch { SpeedMode.NHS=>"NHS", SpeedMode.FHS=>"FHS",SpeedMode.Classic=>"CLASSIC",_=>"HS" };
            readout.Text=Tuning.Mode==SpeedMode.NHS ? $"NHS {Tuning.Level}" : $"{mode} {Tuning.Speed(data):0.00}";
            number.Foreground=sdvx ? cyan : green;
            double value=Tuning.Readout(data,sdvx ? scroll : current);
            number.Text=scroll==0 ? "STOP" : sdvx ? $"LS {value:0.00}" : $"{value:0}";
            Options?.SetTempo(current);
        }
        if (iidx is not null) {
            iidx.Draw(data,Tuning,notes,slots,time,duration,current);
            return;
        }
        double mediaTime=time;
        if (sdvx) time=intro>0 ? -intro : sceneTime;
        var visual=data.Effects(time,Tuning.ChartVisuals);
        if (sdvx) {
            double brightness=Tuning.Display.Immersive ? 1 : 1-.4*Math.Clamp(-visual.Hud,0,1);
            if (stage.Picture.Opacity!=brightness) stage.Picture.Opacity=brightness;
        }
        if (!Tuning.Display.Immersive) visual=visual with { Hud=0 };
        var fade=sdvx && Tuning.ChartVisuals ? data.LaneFade(time) : 1d;
        if (force || sdvx) labelOffset.Y=-height*Tuning.Covers[2]/1000d-visual.Hud*28;
        var view=data.View(time,Tuning.TrackMotion,stage.Run);
        double under=0,padding=0,over=0,span=height,offset=0;
        if (sdvx) {
            stage.Update(sceneTime,duration,Tuning);
            stage.DrawHud(data,mediaTime,duration,Tuning,current,scroll,visual);
            double radians=view.Angle*Math.PI/180,tilt=view.Tilt*Math.PI/180;
            double entrance=Math.Clamp(intro/1.35,0,1);
            span=height*Math.Max(.10,Math.Abs(view.Length))*(1-.14*entrance*entrance);
            fade*=Math.Min(1,Math.Abs(view.Length)/.10);
            // Local Y=0 is the neutral horizon. A camera zoom must never
            // carry the turn pivot off screen along with the projected lane.
            double x=portrait.Width/2,middle=portrait.Height/2-highway.Margin.Top;
            double a=Math.Cos(radians),b=Math.Sin(radians);
            double pivot=portrait.Height*SdvxCameraView.Pivot-highway.Margin.Top;
            double dx=middle*Math.Sin(tilt)+pivot*(b-Math.Sin(tilt));
            double dy=middle*(1-Math.Cos(tilt))+pivot*(Math.Cos(tilt)-a);
            double facing=view.Length<0 ? -1 : 1,flip=height*(1-facing);
            var matrix=new Matrix(a,b,-b*facing,a*facing,x+dx-a*x-b*flip,dy-b*x+a*flip);
            if (!camera.Matrix.Equals(matrix)) camera.Matrix=matrix;
            stage.DrawField(data,Tuning,notes,lasers,slots,time,width*view.Width,view,visual,fade);
            under=stage.HasDeck ? (stage.Skin?["lane_mask"]?.Height ?? 300)*portrait.Width/1080 : portrait.Height*(1-Tuning.TrackPosition/100);
            // Clip overscan outside the portrait, never at the neutral horizon.
            over=Math.Clamp(height*(data.MaxLaneLength-1),0,Math.Max(0,portrait.Height*1.16-height));
            offset=over+height-span;
            padding=Math.Ceiling(Math.Max(0,portrait.Width*1.6-width)*.5+3);
        } else if (force) camera.Matrix=Matrix.Identity;
        surface.Resize(width,height,scale,under,padding,over);
        if (image.Source!=surface.Bitmap) image.Source=surface.Bitmap;
        double imageWidth=width+2*padding,imageHeight=height+under+over;
        if (image.Width!=imageWidth || image.Height!=imageHeight) {
            Canvas.SetLeft(image,-padding);
            Canvas.SetTop(image,-over);
            image.Width=imageWidth;
            image.Height=imageHeight;
        }
        int pressed=surface.Render(data,Tuning,notes,lasers,tones,slots,edges,time,sdvx ? view.Far : 1,
            visual,stage.HasArt && StageReady,stage.Skin,stage.Run,under,width*view.Width,span,offset,fade,view.Travel);
        int changedKeys=force ? -1 : pressedKeys^pressed;
        for (int i=0;i<columns.Length;i++) {
            if ((changedKeys&(1<<i))==0) continue;
            ((TextBlock)labels.Children[i]).Foreground=(pressed&(1<<i))!=0 ? colors[tones[i]] : white;
        }
        pressedKeys=pressed;
    }

    public void Dispose() {
        if (disposed) return;
        disposed=true; exportJob?.Cancel(); StopClock(); ClearOptions();
        stage.Dispose();
        ClearIidx();
        image.Source=null; surface.Dispose();
    }
}

internal sealed partial class BmsChartPreview : Grid, IDisposable
{
    private readonly MediaPlayer player = new() { AutoPlay=false };
    private readonly TextBlock status = new() { Text=Tr("正在准备音频…"), TextWrapping=TextWrapping.Wrap, VerticalAlignment=VerticalAlignment.Center };
    private Backend? worker;
    private bool disposed;
    internal ChartPanel Chart { get; }
    internal MediaPlayer Player => player;

    public BmsChartPreview(Action<object>? initializePicker=null) {
        RowDefinitions.Add(new());
        RowDefinitions.Add(new() { Height=GridLength.Auto });
        Chart = new(player,playButton:true); Children.Add(Chart);
        if (initializePicker is not null)
            Chart.EnableExport(initializePicker,()=>ExportName(System.IO.Path.GetFileNameWithoutExtension(source)+"_chart","chart"),ExportChart);
        player.MediaOpened += (_,_) => DispatcherQueue.TryEnqueue(() => {
            if (!disposed) player.PlaybackSession.PlaybackRate=AudioRates.Selected(Chart.AudioRate!);
        });
        SetRow(status,1); Children.Add(status);
    }
    internal async Task Load(string home, string path) {
        if (disposed || worker is not null) return;
        source=path;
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
