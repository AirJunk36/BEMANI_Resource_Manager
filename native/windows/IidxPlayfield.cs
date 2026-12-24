using System.Diagnostics;
using System.Globalization;
using Microsoft.UI.Composition;
using Microsoft.UI.Xaml.Hosting;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Media;
using Microsoft.UI.Xaml.Media.Imaging;
using CompositionTarget=Microsoft.UI.Xaml.Media.CompositionTarget;
using Windows.Foundation;
using static IIDXResourceViewer.I18n;

namespace IIDXResourceViewer;

internal sealed record IidxTheme(string Slot,int Version,string Label,bool Graph=false);
internal sealed record IidxChoice(int Id,string Label,bool Still=false);
internal sealed record IidxStyle(int Judge=0,int Turn=0,int Lane=0,bool Graph=false);
internal sealed record IidxTarget(string Name,int Custom)
{
    internal IidxTarget(string name) : this(name,name=="%" ? 850 : 0) { }
    internal static readonly string[] Basic=["MAX","AAA+","AAA","AA+","AA","A+","A","EX"];
    internal static readonly string[] Extended=[..Basic,"%","jiko","rival_average","alave","loave","danav","ghost"];
    internal static string DisplayName(string name) => name switch {
        "EX"=>Tr("自定义 EX"), "%"=>"DJ %", "jiko"=>Tr("个人最佳"),
        "rival_average"=>Tr("对手平均"), "alave"=>Tr("全国平均"), "loave"=>Tr("地区平均"),
        "danav"=>Tr("同段位平均"), "ghost"=>Tr("前作 Ghost"), _=>name
    };
    internal bool Reference => Name is "rival_average" or "alave" or "loave" or "danav" or "ghost";
    internal bool Manual => Reference || Name is "EX" or "%";
    internal bool ShowThird => Name!="jiko";
    internal IidxTarget Available(bool extended) => extended || Basic.Contains(Name) ? this : new("AAA");
    internal int Score(int maximum,int best=0) {
        if (Name=="%") return (maximum*Math.Clamp(Custom,0,1000)+999)/1000;
        if (Name=="jiko") return Math.Clamp(best,0,maximum);
        int grade=Name switch {
            "MAX"=>18,"AAA+"=>17,"AAA"=>16,"AA+"=>15,"AA"=>14,"A+"=>13,"A"=>12,_=>0
        };
        return grade==0 ? Math.Clamp(Custom,0,maximum) : (maximum*grade+17)/18;
    }
    internal string Caption(int maximum) => Name switch {
        "MAX"=>"DJ 100%",
        "%"=>"DJ "+(Math.Clamp(Custom,0,1000)/10d).ToString("0.#",CultureInfo.InvariantCulture)+"%",
        "EX"=>"DJ "+(Score(maximum)*100d/Math.Max(1,maximum)).ToString("F1",CultureInfo.InvariantCulture)+"%",
        "rival_average"=>"RIVAL AVG", "alave"=>"NATIONAL AVG", "loave"=>"AREA AVG",
        "danav"=>"CLASS AVG", "ghost"=>"GHOST", "jiko"=>"MY BEST",
        _=>"LV "+Name
    };
}
internal sealed record IidxCatalog(string Audio,string Title,string Artist,int Chart,IidxTheme[] Themes,
    string Difficulty="",int Level=0,IidxChoice[]? Judge=null,IidxChoice[]? Turn=null,IidxChoice[]? Lane=null)
{
    // The options flyout can be opened after the currently selected atlas has loaded.
    internal bool HasGraphTag { get; set; }
    internal IidxTheme? Select(string? slot) =>
        Themes.FirstOrDefault(theme=>theme.Slot==slot) ?? Themes.FirstOrDefault();
}

internal sealed partial class ChartOptions
{
    internal CheckBox? GraphSwitch { get; private set; }
    internal ComboBox? GraphPosition { get; private set; }
    private Action<bool>? setIidxPosition;
    internal void SetIidxPosition(bool supported) => setIidxPosition?.Invoke(supported);

    private void IidxOptions(IidxCatalog catalog, CheckBox enabled, ComboBox theme) {
        var options=new StackPanel { Spacing=6 };
        void AddChoice(string name,IidxChoice[]? choices,Func<int> get,Action<int> set) {
            if (choices is not { Length:>0 }) return;
            var caption=Label(Tr(name)); caption.Width=100;
            var list=new ComboBox { Width=242,FontSize=12,Tag="data",ItemsSource=choices.Select(c=>c.Still ? c.Label+" · "+Tr("静帧") : c.Label).ToArray() };
            AutomationProperties.SetName(list,caption.Text);
            void SyncChoice() => list.SelectedIndex=Math.Max(0,Array.FindIndex(choices,c=>c.Id==get()));
            SyncChoice(); paletteUpdates.Add(SyncChoice);
            list.SelectionChanged+=(_,_)=>{
                if (syncing || list.SelectedIndex<0 || choices[list.SelectedIndex].Id==get()) return;
                set(choices[list.SelectedIndex].Id); redraw(false);
            };
            options.Children.Add(Row(caption,list));
        }
        AddChoice("判定文字",catalog.Judge,()=>Value.IidxStyle.Judge,id=>Value.IidxStyle=Value.IidxStyle with { Judge=id });
        AddChoice("挡板",catalog.Lane,()=>Value.IidxStyle.Lane,id=>Value.IidxStyle=Value.IidxStyle with { Lane=id });
        AddChoice("盘面",catalog.Turn,()=>Value.IidxStyle.Turn,id=>Value.IidxStyle=Value.IidxStyle with { Turn=id });

        var graph=GraphSwitch=new CheckBox { Content=Tr("柱状图") };
        var targets=new StackPanel { Spacing=5 };
        options.Children.Add(graph); options.Children.Add(targets);
        var position=GraphPosition=new ComboBox { Width=242,Tag="data" };
        var positionTitle=Label(Tr("柱状图位置")); positionTitle.Width=100;
        AutomationProperties.SetName(position,positionTitle.Text);
        var positionRow=Row(positionTitle,position);
        positionRow.Visibility=Visibility.Collapsed;
        targets.Children.Add(positionRow);
        bool? doublePlay=null;
        bool settingPosition=false;
        setIidxPosition=supported=>{
            settingPosition=true;
            positionRow.Visibility=supported ? Visibility.Visible : Visibility.Collapsed;
            bool dp=Value.Side=="DP";
            if (doublePlay!=dp) {
                doublePlay=dp;
                position.ItemsSource=dp ? new[]{Tr("右侧"),Tr("左侧")} : new[]{Tr("外侧"),Tr("内侧")};
            }
            position.SelectedIndex=Value.IidxGraphInside ? 1 : 0;
            settingPosition=false;
        };
        position.SelectionChanged+=(_,_)=>{
            if (syncing || settingPosition || position.SelectedIndex<0 || Value.IidxGraphInside==(position.SelectedIndex==1)) return;
            Value.IidxGraphInside=position.SelectedIndex==1;
            redraw(false);
        };
        int maximum=Math.Max(1,data.Notes.Sum(note=>note[1]>note[0] ? 4 : 2));
        var bestTitle=Label(Tr("个人最佳")); bestTitle.Width=100;
        var best=new NumberBox { Width=242,Minimum=0,Maximum=maximum,SmallChange=1,
            SpinButtonPlacementMode=NumberBoxSpinButtonPlacementMode.Compact };
        AutomationProperties.SetName(best,bestTitle.Text+" EX");
        AutomationProperties.SetAutomationId(best,"chart.graph.best");
        targets.Children.Add(Row(bestTitle,best));
        var goalTitle=Label(Tr("目标分数")); goalTitle.Width=100;
        var goal=new ComboBox { Width=242,Tag="data" };
        AutomationProperties.SetName(goal,goalTitle.Text);
        AutomationProperties.SetAutomationId(goal,"chart.graph.target");
        targets.Children.Add(Row(goalTitle,goal));
        var inputTitle=Label("EX"); inputTitle.Width=100;
        var custom=new NumberBox { Width=242,Minimum=0,Maximum=maximum,
            SpinButtonPlacementMode=NumberBoxSpinButtonPlacementMode.Compact };
        AutomationProperties.SetAutomationId(custom,"chart.graph.custom");
        var inputRow=Row(inputTitle,custom);
        targets.Children.Add(inputRow);

        bool settingTarget=false;
        string[] keys=[];
        var saved=new Dictionary<string,int>();
        void UpdateTargets() {
            settingTarget=true;
            var current=Value.Goal2.Available(catalog.HasGraphTag);
            var choices=catalog.HasGraphTag ? IidxTarget.Extended : IidxTarget.Basic;
            if (choices!=keys) {
                keys=choices;
                goal.ItemsSource=keys.Select(IidxTarget.DisplayName).ToArray();
            }
            best.Value=Value.Goal1.Score(maximum);
            goal.SelectedIndex=Array.IndexOf(keys,current.Name);
            inputRow.Visibility=current.Manual ? Visibility.Visible : Visibility.Collapsed;
            bool percent=current.Name=="%";
            inputTitle.Text=percent ? "DJ %" : "EX";
            AutomationProperties.SetName(custom,goalTitle.Text+" "+inputTitle.Text);
            custom.SmallChange=percent ? .1 : 1;
            custom.Maximum=percent ? 100 : maximum;
            custom.Value=percent ? Math.Clamp(current.Custom,0,1000)/10d : current.Score(maximum);
            settingTarget=false;
        }
        UpdateTargets();
        paletteUpdates.Add(()=>{ saved.Clear(); UpdateTargets(); });
        setIidxPosition+=_=>UpdateTargets();
        best.ValueChanged+=(_,args)=>{
            if (syncing || settingTarget || !double.IsFinite(args.NewValue)) return;
            int score=(int)Math.Round(args.NewValue,MidpointRounding.AwayFromZero);
            if (args.NewValue!=score) { settingTarget=true; best.Value=score; settingTarget=false; }
            Value.Goal1=new("EX",score);
            redraw(false);
        };
        goal.SelectionChanged+=(_,_)=>{
            if (syncing || settingTarget || goal.SelectedIndex<0) return;
            var name=keys[goal.SelectedIndex];
            if (name==Value.Goal2.Name) return;
            if (Value.Goal2.Manual) saved[Value.Goal2.Name]=Value.Goal2.Custom;
            Value.Goal2=saved.TryGetValue(name,out int previous) ? new(name,previous) : new(name);
            UpdateTargets();
            redraw(false);
        };
        custom.ValueChanged+=(_,args)=>{
            if (syncing || settingTarget || !double.IsFinite(args.NewValue) || !Value.Goal2.Manual) return;
            double scale=Value.Goal2.Name=="%" ? 10 : 1;
            int value=(int)Math.Round(args.NewValue*scale,MidpointRounding.AwayFromZero);
            if (args.NewValue!=value/scale) { settingTarget=true; custom.Value=value/scale; settingTarget=false; }
            Value.Goal2=Value.Goal2 with { Custom=value };
            redraw(false);
        };
        void Show() {
            bool available=catalog.Select(Value.IidxSlot)?.Graph==true;
            graph.Visibility=available ? Visibility.Visible : Visibility.Collapsed;
            graph.IsChecked=Value.IidxStyle.Graph;
            targets.Visibility=available && Value.IidxStyle.Graph ? Visibility.Visible : Visibility.Collapsed;
            options.Visibility=enabled.IsChecked==true ? Visibility.Visible : Visibility.Collapsed;
        }
        Show(); paletteUpdates.Add(Show);
        theme.SelectionChanged+=(_,_)=>Show();
        enabled.Checked+=(_,_)=>Show(); enabled.Unchecked+=(_,_)=>Show();
        void UpdateGraph(object sender,RoutedEventArgs e) {
            if (syncing) return;
            Value.IidxStyle=Value.IidxStyle with { Graph=graph.IsChecked==true };
            Show(); redraw(false);
        }
        graph.Checked+=UpdateGraph; graph.Unchecked+=UpdateGraph;
        Children.Add(options);
    }
}

internal sealed partial class ChartPanel
{
    private readonly Viewbox iidxView=new() { Stretch=Stretch.Uniform,Visibility=Visibility.Collapsed };
    private IidxPlayfield? iidx;
    private IidxTheme? selectedTheme;
    private IidxStyle? selectedStyle;
    private SdvxSkin? iidxSkin;
    private int iidxRevision;
    internal event Action? IidxChanged;
    internal bool IidxReady => iidx is not null;
    internal Grid? IidxMovie => iidx?.Movies.FirstOrDefault();
    internal int IidxMovieCount => iidx?.Movies.Length ?? 0;
    internal Task IidxLoad { get; private set; }=Task.CompletedTask;

    private void InstallIidx(IidxPlayfield? next) {
        if (next==iidx) return;
        iidx?.Dispose();
        iidx=next;
        if (!offline && Timeline?.Iidx is {} catalog) catalog.HasGraphTag=next?.HasGraphTag==true;
        Options?.SetIidxPosition(next?.CanPosition==true);
        iidxView.Child=next?.Screen;
        iidxView.Visibility=next is null ? Visibility.Collapsed : Visibility.Visible;
        // Keep the ordinary lanes measured, ready for instant fallback.
        highway.Opacity=next is null ? 1 : 0;
        IidxChanged?.Invoke();
    }

    private void ClearIidx() {
        if (selectedTheme is null) return;
        iidxRevision++;
        selectedTheme=null; selectedStyle=null; iidxSkin=null;
        IidxLoad=Task.CompletedTask;
        stage.Report("");
        InstallIidx(null);
    }

    private void ConfigureIidx(ChartTimeline data) {
        Tuning.IidxSource=data.Iidx?.Audio;
        if (!Tuning.IidxUI || skinWorker is null || data.Iidx is not {} catalog ||
            catalog.Select(Tuning.IidxSlot) is not {} theme) {
            ClearIidx();
            return;
        }
        if (theme==selectedTheme && selectedStyle==Tuning.IidxStyle) {
            if (iidxSkin is not null) {
                if (iidx is null || iidx.Side!=Tuning.Side ||
                    (iidx.CanPosition && iidx.Side=="DP" && iidx.Inside!=Tuning.IidxGraphInside))
                    SelectSide(data,iidxSkin);
                else iidx.PositionGraph(Tuning.IidxGraphInside);
            }
            return;
        }
        Options?.SetIidxPosition(false);
        selectedTheme=theme; selectedStyle=Tuning.IidxStyle;
        iidxSkin=null;
        IidxLoad=LoadIidx(data,catalog,theme,Tuning.IidxStyle,skinWorker,++iidxRevision);
    }

    private void SelectSide(ChartTimeline data,SdvxSkin skin) {
        string suffix=Tuning.Side.ToLowerInvariant();
        if (skin["frame_"+suffix] is null || !skin.Layout.ContainsKey("movie_"+suffix)) {
            InstallIidx(null);
            stage.Report(Tr("未找到配套素材"));
            return;
        }
        InstallIidx(new(data,skin,Tuning.Side,offline,Tuning.IidxGraphInside));
        stage.Report("");
    }

    private async Task LoadIidx(ChartTimeline data,IidxCatalog catalog,IidxTheme theme,IidxStyle style,Backend core,int revision) {
        try {
            stage.Report(Tr("正在读取谱面…"),true);
            var atlas=await core.Request<SdvxSkin.Atlas>("iidx_skin",new(){
                ["audio"]=catalog.Audio, ["slot"]=theme.Slot, ["judge"]=style.Judge,
                ["turn"]=style.Turn, ["lane"]=style.Lane, ["graph"]=style.Graph && theme.Graph
            });
            if (revision!=iidxRevision) return;
            // The core key includes the source revision, not just the edition number.
            var skin=SdvxSkin.Find(atlas.Key);
            if (skin is null) {
                skin=await Task.Run(()=>new SdvxSkin(atlas));
                if (revision!=iidxRevision) return;
                SdvxSkin.Remember(atlas.Key,skin);
            }
            iidxSkin=skin;
            SelectSide(data,skin);
            Draw(true);
        } catch (Exception error) {
            if (revision!=iidxRevision) return;
            InstallIidx(null);
            stage.Report(Tr(error.Message));
            Draw(true);
        }
    }
}

// All dimensions come from the selected frame. Keep a single 1920 × 1080
// coordinate system for the skin, the live movie and the exported composite.
internal sealed class IidxPlayfield : IDisposable
{
    internal readonly Canvas Screen=new() { Width=1920,Height=1080,Background=new SolidColorBrush(Microsoft.UI.Colors.Black) };
    internal readonly SdvxSkin Skin;
    internal readonly string Side;
    internal double[][] Video => MovieAreas(Skin.Layout,suffix,RightMovies,centerOffset.X);
    internal readonly bool CanPosition;
    internal bool Inside { get; private set; }
    private bool RightMovies => Side=="DP" && Inside;
    private readonly Canvas centerLayer=new(),graphLayer=new();
    private readonly TranslateTransform centerOffset=new(),graphOffset=new();
    private readonly double[]? motion;
    private long motionStart;
    private double position,motionFrom;
    private bool animating;
    internal readonly Grid[] Movies;
    private readonly List<SpriteVisual> mirrors=[];
    private CompositionVisualSurface? movieSurface;
    private CompositionSurfaceBrush? movieBrush;
    private readonly string suffix;
    private sealed record Deck(ChartSurface Surface,int Offset,bool Right,string Name,double Center,Image[] Cells,double[] Hits) {
        public int LastJudgment=-1,LastColor=-1,LastLift=-1;
    }
    private readonly List<Deck> lanes=[];
    private readonly List<RotateTransform> turntables=[];
    private readonly Dictionary<string,WriteableBitmap> cache=[];
    private readonly Dictionary<string,Image[]> digits=[];
    private readonly double[] hits;
    private readonly RectangleGeometry? gauge;
    private readonly string percentGlyphs;
    private readonly Dictionary<string,TextBlock> labels=[];
    private readonly List<(Image Image,double Y,double Travel)> markers=[];
    private readonly bool classicJudge;
    private sealed record GraphColumn(Rect Bounds,RectangleGeometry? Fill,RectangleGeometry? Target,bool ShowValue);
    private readonly List<GraphColumn> bars=[];
    private readonly Canvas targetLayer=new();
    private Viewbox? targetLabel;
    private Image? graphHeading,targetTag,referenceText;
    internal bool HasGraphTag => targetTag!=null;
    private bool fixedDelta;
    private IidxTarget? goal1,goal2;
    private readonly bool hd;
    private static readonly string[] judges=["judge_white","judge_blue","judge_pink"];
    private int previousCount=-1,previousBpm=-1,previousSpeed=-1;

    private Rect Box(string name) {
        var area=RightMovies ? Skin.Layout.GetValueOrDefault(name+"_dp_right") : null;
        area??=Skin.Layout.GetValueOrDefault(name+"_"+suffix);
        return area is [var x,var y,var w,var h] && w>0 && h>0 ? new(x,y,w,h) : default;
    }

    private Canvas Region(string key,Rect rect) {
        if (key is "graph_delta_2" or "graph_value_2") return targetLayer;
        if (key.StartsWith("graph_",StringComparison.Ordinal)) return graphLayer;
        double middle=rect.X+rect.Width*.5;
        return motion is not null && middle>=motion[0] && middle<motion[0]+motion[1] ? centerLayer : Screen;
    }

    private T Add<T>(T element,Rect rect,Canvas? layer=null) where T:FrameworkElement {
        element.Width=rect.Width; element.Height=rect.Height;
        Canvas.SetLeft(element,rect.X); Canvas.SetTop(element,rect.Y);
        (layer ?? Screen).Children.Add(element);
        return element;
    }

    private WriteableBitmap? Texture(string key) {
        if (cache.TryGetValue(key,out var image)) return image;
        if (Skin[key] is not {} sprite) return null;
        return cache[key]=sprite.Image();
    }

    private Image? Sprite(string key,Rect rect,Canvas? layer=null) {
        if (rect.Width==0 || Texture(key) is not {} source) return null;
        return Add(new Image { Source=source,Stretch=Stretch.Fill },rect,layer ?? Region(key,rect));
    }

    private TextBlock Label(Rect rect,double font,Canvas layer) {
        return Add(new TextBlock {
            Tag="data", TextAlignment=TextAlignment.Center,FontSize=font,MaxLines=1,
            FontWeight=Microsoft.UI.Text.FontWeights.SemiBold, Foreground=new SolidColorBrush(Microsoft.UI.Colors.White)
        },rect,layer);
    }

    private void Text(string value,Rect rect,Canvas? layer=null) {
        if (string.IsNullOrWhiteSpace(value) || rect.Width==0) return;
        var label=new TextBlock { Text=value,Tag="data",FontSize=rect.Height*.84,MaxLines=1,
            FontWeight=Microsoft.UI.Text.FontWeights.SemiBold,Foreground=new SolidColorBrush(Microsoft.UI.Colors.White) };
        Add(new Viewbox { Child=label,Stretch=Stretch.Uniform,StretchDirection=StretchDirection.DownOnly },rect,layer ?? Region("",rect));
    }

    internal static double[][] MovieAreas(Dictionary<string,double[]> layout,string suffix,bool right=false,double dx=0) {
        var areas=new List<double[]>();
        string prefix=right ? "movie_right_" : "movie_";
        for (int i=0;i<(suffix!="dp" ? 1 : right ? 2 : 4);i++) {
            string key=prefix+(i==0 ? suffix : $"{i}_{suffix}");
            var area=layout.GetValueOrDefault(key);
            if (area is not [var x,var y,var w,var h] ||
                !(x+dx>=0 && y>=0 && w>=1 && h>=1 && x+dx+w<=1920 && y+h<=1080)) continue;
            areas.Add(dx==0 ? area : [x+dx,y,w,h]);
        }
        return areas.ToArray();
    }

    internal static double GraphPosition(double from,bool inside,double elapsed) {
        double progress=Math.Sin(Math.Clamp(elapsed*2,0,1)*Math.PI*.5);
        return from+((inside ? 1 : 0)-from)*progress;
    }

    private void ApplyPosition(double value) {
        position=value;
        if (motion is null) return;
        centerOffset.X=motion[2]*value;
        graphOffset.X=motion[3]*value;
    }

    internal void PositionGraph(bool inside) {
        if (motion is null || Inside==inside) return;
        Inside=inside;
        motionFrom=position;
        motionStart=Stopwatch.GetTimestamp();
        if (!animating) CompositionTarget.Rendering+=AnimatePosition;
        animating=true;
    }

    private void AnimatePosition(object? sender,object args) {
        double elapsed=Stopwatch.GetElapsedTime(motionStart).TotalSeconds;
        ApplyPosition(GraphPosition(motionFrom,Inside,elapsed));
        if (elapsed<.5) return;
        CompositionTarget.Rendering-=AnimatePosition;
        animating=false;
    }

    // Repeat the live BGA/Layer surface, never the media player or audio stream.
    // Moving the player back to the main stage also empties every mirror.
    private void MirrorMovie() {
        var source=ElementCompositionPreview.GetElementVisual(Movies[0]);
        var compositor=source.Compositor;
        movieSurface=compositor.CreateVisualSurface();
        movieSurface.SourceVisual=source;
        movieSurface.SourceSize=new((float)Movies[0].Width,(float)Movies[0].Height);
        movieBrush=compositor.CreateSurfaceBrush(movieSurface);
        movieBrush.Stretch=CompositionStretch.Uniform;
        foreach (var window in Movies.Skip(1)) {
            var visual=compositor.CreateSpriteVisual();
            visual.Size=new((float)window.Width,(float)window.Height);
            visual.Brush=movieBrush;
            ElementCompositionPreview.SetElementChildVisual(window,visual);
            mirrors.Add(visual);
        }
    }

    internal IidxPlayfield(ChartTimeline data,SdvxSkin skin,string side,bool offline,bool inside) {
        Skin=skin; Side=side; suffix=side.ToLowerInvariant();
        var song=data.Iidx!;
        if (side!="DP" && skin.Layout.GetValueOrDefault("graph_motion_"+suffix) is { Length:4 } offsets &&
            offsets[1]>0 && skin["center_"+suffix]!=null) motion=offsets;
        CanPosition=Box("graph").Width>0 && (motion is not null ||
            (side=="DP" && skin.Layout.ContainsKey("movie_right_dp")));
        Inside=CanPosition && inside;
        var viewport=new Rect(0,0,1920,1080);
        Screen.Clip=new RectangleGeometry { Rect=viewport };
        string frame=RightMovies && skin["frame_dp_right"]!=null ? "frame_dp_right" : "frame_"+suffix;
        if (Sprite(frame,viewport,Screen) is null) throw new InvalidDataException("预览帧格式无效");
        centerLayer.RenderTransform=centerOffset; graphLayer.RenderTransform=graphOffset;
        Add(centerLayer,viewport);
        Add(graphLayer,viewport);
        if (motion!=null) Sprite("center_"+suffix,new(motion[0],0,motion[1],1080),centerLayer);
        Movies=MovieAreas(skin.Layout,suffix,RightMovies).Select(area=>
            Add(new Grid { Background=new SolidColorBrush(Microsoft.UI.Colors.Black) },
                new Rect(area[0],area[1],area[2],area[3]),centerLayer)).ToArray();
        // New scenes and offline exports start in the selected final layout.
        if (RightMovies) graphOffset.X=-Box("graph").X;
        else ApplyPosition(Inside ? 1 : 0);
        if (!offline && Movies.Length>1) MirrorMovie();
        Text(song.Title,Box("title"));
        Text(song.Artist,Box("artist"));
        string difficulty=song.Difficulty.ToLowerInvariant();
        string badge=side=="DP" && skin[difficulty+"_dp"]!=null ? difficulty+"_dp" : difficulty;
        var badgeArea=Box("difficulty_"+difficulty);
        if (badgeArea.Width<=0) badgeArea=Box("difficulty");
        if (Sprite(badge,badgeArea) is null)
            Text(difficulty.ToUpperInvariant(),badgeArea);
        Sprite("level_prefix",Box("level_prefix"));
        if (song.Level>0 && Sprite("level_"+song.Level,Box("level")) is null)
            Text(song.Level.ToString(),Box("level"));
        if (Sprite(side=="2P" ? "gauge_2p" : "gauge_1p",Box("gauge")) is {} strip)
            strip.Clip=gauge=new RectangleGeometry();
        // Groove Gauge uses three independent slots, even when leading digits are blank.
        percentGlyphs=side=="DP" && Skin["percent_dp_0"] is not null ? "percent_dp" : "percent";
        Rect[] percentSlots=[Box("percent_0"),Box("percent_1"),Box("percent_2")];
        if (Skin[percentGlyphs+"_0"] is not null && percentSlots.All(r=>r.Width>0))
            digits["percent"]=percentSlots.Select(r=>Add(new Image { Stretch=Stretch.Fill },r,Region("percent",r))).ToArray();
        classicJudge=Skin.Layout.ContainsKey("judge_1p_1");
        hd=Skin["judge_white"]?.Height>=90;
        hits=HitTimes(data.Notes);
        if (Box("graph") is { Width:>0 } graph) BuildGraph(graph);

        void Lane(string name,bool right,int offset) {
            if (skin.Layout.GetValueOrDefault("lane_"+name) is not [var x,var y,var w,var h] || w<=0 || h<=0)
                throw new InvalidDataException("预览帧格式无效");
            if (Skin["marker"] is {} point && skin.Layout.GetValueOrDefault("progress_"+name) is [var px,var py,var pw,var ph]) {
                double height=pw*point.Height/point.Width;
                if (Sprite("marker",new(px,py,pw,height),Screen) is {} marker)
                    markers.Add((marker,py,Math.Max(0,ph-height)));
            }
            var surface=new ChartSurface();
            surface.Resize(440,728,1);
            Add(new Image { Source=surface.Bitmap,Stretch=Stretch.Fill },new(x,y,w,h));
            double center=side=="DP" ? (right ? 1245 : 675) : right ? (hd ? 1627 : 1627.5) : (hd ? 293 : 292.5);
            var cells=Enumerable.Range(0,classicJudge ? 6 : 5).Select(_=>Add(new Image { Stretch=Stretch.Fill },default)).ToArray();
            // A DP chart shares its combo but triggers GREAT independently on each deck.
            var localHits=data.Layout=="dp" ? HitTimes(data.Notes,right) : hits;
            lanes.Add(new(surface,offset,right,name,center,cells,localHits));
            if (skin.Layout.GetValueOrDefault("turn_"+name) is [var tx,var ty,var tw,var th] &&
                Sprite("turn",new(tx,ty,tw,th),Screen) is {} dial) {
                var rotation=new RotateTransform { CenterX=tw/2,CenterY=th/2 };
                dial.RenderTransform=rotation;
                turntables.Add(rotation);
            }
        }
        if (side=="DP") { Lane("dp_l",false,0); Lane("dp_r",true,8); }
        else Lane(suffix,side=="2P",0);
    }

    internal static double[] HitTimes(double[][] notes,bool? right=null) {
        var times=new List<double>(right is null ? notes.Length : notes.Length/2);
        foreach (var note in notes) {
            if (right.HasValue && (note[2]>=8)!=right.Value) continue;
            times.Add(note[0]);
            if (note[1]>note[0]) times.Add(note[1]);
        }
        times.Sort();
        return times.ToArray();
    }

    private void Number(string name,string text,string? field=null,bool useSprites=true) {
        field??=name;
        if (!digits.TryGetValue(field,out var cells) || !useSprites) {
            var rect=Box(field);
            if (rect.Width==0) return;
            var layer=Region(field,rect);
            if (!useSprites || Skin[name+"_0"] is null) {
                if (cells!=null) foreach (var cell in cells) cell.Source=null;
                if (!labels.TryGetValue(field,out var label)) {
                    labels[field]=label=Label(rect,rect.Height*.78,layer);
                    if (field.StartsWith("graph_delta_",StringComparison.Ordinal)) label.TextAlignment=TextAlignment.Right;
                }
                label.Text=text.Trim();
                return;
            }
            double step=rect.Width/(text.Length-(text.Contains('.') ? .7 : 0)),x=rect.X;
            digits[field]=cells=new Image[text.Length];
            for (int i=0;i<text.Length;i++) {
                double w=text[i]=='.' ? step*.3 : step,h=text[i]=='.' ? rect.Height*.32 : rect.Height;
                cells[i]=Add(new Image { Stretch=Stretch.Uniform },new(x,rect.Bottom-h,w,h),layer);
                x+=w;
            }
        }
        if (labels.TryGetValue(field,out var fallback)) fallback.Text="";
        for (int i=0;i<cells.Length;i++) {
            string key=text[i]=='.' ? "dot" : text[i].ToString();
            if (field is "graph_score" or "graph_pace") {
                bool dim=text[i]==' ';
                cells[i].Opacity=dim ? .5 : 1;
                if (dim) key="0";
            }
            cells[i].Source=key==" " ? null : Texture(name+"_"+key);
        }
    }

    private void BuildGraph(Rect panel) {
        if (Sprite("graph_panel_"+suffix,panel) is null && Sprite("graph_panel",panel) is null) return;
        for (int i=0;i<3;i++) {
            var column=Box("graph_bar_"+i);
            var layer=i==2 ? Add(targetLayer,new Rect(0,0,1920,1080),graphLayer) : graphLayer;
            RectangleGeometry? Indicator(double opacity) {
                if (Sprite("graph_"+i,column,layer) is not {} element) return null;
                element.Opacity=opacity;
                var clip=new RectangleGeometry();
                element.Clip=clip;
                return clip;
            }
            var target=i==0 ? null : Indicator(.24);
            var active=Indicator(1);
            bars.Add(new(column,active,target,Box("graph_value_"+i).Width>0));
        }
        fixedDelta=Box("graph_fixed").Width>0;
        if (Box("graph_heading") is { Width:>0 } headingBox)
            graphHeading=Add(new Image { Stretch=Stretch.Fill },headingBox,graphLayer);
        if (Box("graph_tag") is { Width:>0 } tag) {
            targetTag=Add(new Image { Stretch=Stretch.Fill },tag,targetLayer);
            referenceText=Add(new Image { Stretch=Stretch.Fill },tag,targetLayer);
        }
        // The in-chart comparison captions span multiple columns and sit above every bar.
        for (int i=0;i<3;i++) {
            if (i>0) Sprite("graph_caption_"+i,Box("graph_caption_"+i),i==2 ? targetLayer : graphLayer);
            var rect=Box("graph_label_"+i);
            if (i==2 && rect.Width==0) rect=Box("graph_tag");
            if (rect.Width<=0) continue;
            if (i==2) {
                targetLabel=Add(new Viewbox { Stretch=Stretch.Uniform },rect,targetLayer);
                continue;
            }
            var (key,title)=i==0 ? ("graph_text_you","YOU") : ("graph_text_mybest","MY BEST");
            if (Texture(key) is {} heading)
                Add(new Image { Source=heading,Stretch=Stretch.Uniform },rect,graphLayer);
            else Text(title,rect,graphLayer);
        }
    }

    private UIElement TargetHeading(string caption) {
        var row=new StackPanel { Orientation=Orientation.Horizontal };
        foreach (char c in caption) {
            if (Texture("graph_char_"+(int)c) is not {} glyph)
                return new TextBlock { Text=caption,Tag="data",MaxLines=1,
                    FontWeight=Microsoft.UI.Text.FontWeights.SemiBold,Foreground=new SolidColorBrush(Microsoft.UI.Colors.White) };
            row.Children.Add(new Image { Source=glyph,Width=glyph.PixelWidth,Height=glyph.PixelHeight });
        }
        return row;
    }

    private void UpdateTarget(IidxTarget target,int maximum) {
        if (graphHeading!=null)
            graphHeading.Source=Texture("graph_heading_"+target.Name) ?? Texture("graph_heading_pacemaker");
        targetLayer.Visibility=target.ShowThird ? Visibility.Visible : Visibility.Collapsed;
        if (!target.ShowThird) return;
        if (targetTag!=null)
            targetTag.Source=target.Name=="ghost" ? Texture("graph_tag_ghost") ?? Texture("graph_tag") : Texture("graph_tag");
        var reference=target.Reference ? Texture("graph_text_"+target.Name) : null;
        if (referenceText!=null) referenceText.Source=reference;
        if (targetLabel!=null) targetLabel.Child=reference==null ? TargetHeading(target.Caption(maximum)) : null;
    }

    internal static string GraphScore(int value) =>
        Math.Clamp(value,0,9999).ToString(CultureInfo.InvariantCulture).PadLeft(4);

    internal static string GraphDelta(int value,bool fixedWidth=false) =>
        Math.Clamp(value,-9999,9999).ToString(fixedWidth ? "+0000;-0000;+0000" : "+0;-0;+0",CultureInfo.InvariantCulture).PadLeft(5);

    private void DrawGraph(int ex,ChartTuning tuning) {
        int max=Math.Max(1,hits.Length*2);
        var selected=tuning.Goal2.Available(HasGraphTag);
        if (goal2!=tuning.Goal2) UpdateTarget(selected,max);
        goal1=tuning.Goal1; goal2=tuning.Goal2;
        int best=goal1.Score(max),pace=selected.Score(max,best);
        Number("graph_digit",GraphScore(ex),"graph_score");
        Number("graph_digit",GraphScore(pace),"graph_pace");
        for (int i=0;i<bars.Count;i++) {
            if (i==2 && !selected.ShowThird) continue;
            var bar=bars[i];
            int target=i==0 ? ex : i==1 ? best : pace;
            double value=i==0 ? ex : target*(double)ex/max;
            double height=bar.Bounds.Height;
            double fill=height*value/max,level=height*target/max;
            if (bar.Target!=null) bar.Target.Rect=new(0,height-level,bar.Bounds.Width,level);
            if (bar.Fill!=null) bar.Fill.Rect=new(0,height-fill,bar.Bounds.Width,fill);
            if (bar.ShowValue) Number("graph_digit",GraphScore(target),"graph_value_"+i);
            if (i==0) continue;
            int difference=ex-(int)Math.Ceiling(value);
            string delta=GraphDelta(difference,fixedDelta);
            string style=difference<0 ? "graph_minus" : "graph_plus";
            Number(style,delta,"graph_delta_"+i,delta.All(c=>c==' ' || Skin[style+"_"+c]!=null));
        }
    }

    // The judge sprite includes transparent padding. Use the native advance
    // and overlap instead of laying out the full cell width as a font.
    internal static (double X,double First,double Step) ComboLayout(double center,int length,bool hd) {
        int width=hd ? 250 : 170;
        double scale=hd ? 1 : 1.5;
        int pitch=hd ? 55 : 37;
        int overlap=hd ? 16 : 11;
        double x=center-((width+pitch*length-overlap)/2+overlap)*scale;
        return (x,x+(width-overlap)*scale,pitch*scale);
    }

    internal static int JudgmentPhase(double age,bool classic) {
        if (age<0 || age>=(classic ? .5 : .23)) return -1;
        int frame=(int)(age*60);
        return classic ? (((30-frame)%6/2) switch { 1=>2, 2=>1, _=>0 }) : frame%3;
    }

    private void DrawJudgment(Deck lane,int count,double time,int lift) {
        var local=lane.Hits;
        int index=local==hits ? count : ChartTrack.LowerBound(local,Math.BitIncrement(time));
        int color=index==0 ? -1 : JudgmentPhase(time-local[index-1],classicJudge);
        if (color==lane.LastColor && (color<0 || (count==lane.LastJudgment && lift==lane.LastLift))) return;
        lane.LastColor=color; lane.LastJudgment=count; lane.LastLift=lift;
        if (color<0 || Skin[judges[color]] is null) {
            foreach (var cell in lane.Cells) cell.Source=null;
            return;
        }
        double scale=classicJudge ? 3 : hd ? 1 : 1.5;
        double heightScale=classicJudge ? 2.25 : scale;
        string value=Math.Min(classicJudge ? 99999 : 9999,count).ToString(CultureInfo.InvariantCulture);
        var layout=ComboLayout(lane.Center,value.Length,hd);
        double y=hd ? 515 : 513;
        if (classicJudge && Skin.Layout.GetValueOrDefault($"judge_{lane.Name}_{value.Length}") is [var x,var top,var first,var step]) {
            layout=(x,first,step);
            y=top;
        }
        y-=(classicJudge ? 729 : 728)*lift/1000d;
        for (int i=0;i<lane.Cells.Length;i++) {
            var image=lane.Cells[i];
            if (i>value.Length) { image.Source=null; continue; }
            var texture=Texture(i==0 ? judges[color] : "combo_"+value[i-1]+"gbr"[color]);
            image.Source=texture;
            if (texture is null) continue;
            image.Width=texture.PixelWidth*scale; image.Height=texture.PixelHeight*heightScale;
            Canvas.SetLeft(image,i==0 ? layout.X : layout.First+(i-1)*layout.Step);
            Canvas.SetTop(image,y);
        }
    }

    internal void Draw(ChartTimeline data,ChartTuning tuning,ChartTrack notes,int[] slots,double time,double duration,double bpm) {
        int count=ChartTrack.LowerBound(hits,Math.BitIncrement(time));
        if (bars.Count>0 && (count!=previousCount || goal1!=tuning.Goal1 || goal2!=tuning.Goal2))
            DrawGraph(count*2,tuning);
        if (count!=previousCount) {
            previousCount=count;
            int percent=Math.Min(100,22+2*(int)(count*78d/Math.Max(1,hits.Length)));
            Number("score",Math.Min(9999,count*2).ToString("D4"));
            Number("maxcombo",Math.Min(9999,count).ToString("D4"));
            Number(percentGlyphs,percent.ToString().PadLeft(3),field:"percent");
            if (gauge is not null) {
                var rect=Box("gauge");
                double w=rect.Width*percent/100;
                gauge.Rect=new(Side=="2P" ? rect.Width-w : 0,0,w,rect.Height);
            }
        }
        int rate=Math.Clamp((int)Math.Round(bpm),0,999),speed=(int)Math.Round(tuning.Speed(data)*100);
        if (rate!=previousBpm) { previousBpm=rate; Number("bpm",rate.ToString().PadLeft(3)); }
        if (speed!=previousSpeed) {
            previousSpeed=speed;
            Number("speed",(speed/100d).ToString("0.00",CultureInfo.InvariantCulture).PadLeft(5));
        }
        foreach (var (marker,y,travel) in markers)
            Canvas.SetTop(marker,y+travel*Math.Clamp(time/Math.Max(.01,duration),0,1));
        foreach (var rotation in turntables) rotation.Angle=(time*200)%360;
        foreach (var lane in lanes) {
            lane.Surface.RenderIidx(data,tuning,notes,slots,time,Skin,lane.Offset,lane.Right);
            DrawJudgment(lane,count,time,tuning.Covers[2]);
        }
    }

    public void Dispose() {
        if (animating) CompositionTarget.Rendering-=AnimatePosition;
        animating=false;
        for (int i=0;i<mirrors.Count;i++) {
            ElementCompositionPreview.SetElementChildVisual(Movies[i+1],null);
            mirrors[i].Dispose();
        }
        mirrors.Clear();
        movieBrush?.Dispose(); movieSurface?.Dispose();
        foreach (var lane in lanes) lane.Surface.Dispose();
    }
}

// Transparent lane overlays use the shared premultiplied BGRA rasterizer.
// The frame itself is never decoded or redrawn in the playback loop.
internal sealed partial class ChartSurface
{
    private static readonly string[] explosions=Enumerable.Range(0,9).Select(i=>"exp_"+i).ToArray();
    private static readonly string[] styles=["white","black","turn"];
    private static readonly string[] chips=styles.Select(style=>"note_"+style).ToArray();
    private static readonly string[] beams=styles.Select(style=>"beam_"+style).ToArray();
    private static readonly string[] holdStarts=styles.Select(style=>"hold_"+style+"_start").ToArray();
    private static readonly string[] ends=styles.Select(style=>"hold_"+style+"_end").ToArray();
    private static readonly string[][] holds=styles.Select(style=>Enumerable.Range(0,3).Select(i=>$"hold_{style}_beam{i}").ToArray()).ToArray();

    internal void RenderIidx(ChartTimeline data,ChartTuning tuning,ChartTrack notes,int[] slots,double time,
        SdvxSkin skin,int offset,bool right) {
        Array.Clear(pixels);
        const double w=440,h=728;
        double line=h*(1-tuning.Covers[2]/1000d),beat=data.Beat(time);
        double span=(174000d/36000)/tuning.Speed(data),end=data.Seconds(beat+span);
        double Y(double seconds)=>line-h*(data.Beat(seconds)-beat)/span;
        void Blit(SdvxSkin.Sprite sprite,double x,double y,double width,double height,double alpha=1) =>
            Texture(sprite,x,x+width,x,x+width,y,y+height,alpha);
        for (int i=ChartTrack.LowerBound(data.Bars,time);i<data.Bars.Length && data.Bars[i]<=end;i++) {
            double y=Y(data.Bars[i]);
            if (skin["line"] is {} bar) Blit(bar,4,y-1,432,2);
            else Box(4,y-1,432,2,silver,.6);
        }
        if (tuning.Covers[2]>0) Box(0,line,w,h-line,dark);

        foreach (var note in notes.Visible(time-.15,end)) {
            int key=slots[(int)note[2]]-offset;
            if ((uint)key>=8 || note[1]<time-.15) continue;
            // 7 keys span 328 px. The 90 px platter has a 14 px gap.
            int index=right ? key : key-1;
            bool turn=index is -1 or 7;
            int tone=turn ? 2 : index%2;
            double width=tone==0 ? 52 : turn ? 90 : 40;
            double x=turn ? (right ? 346 : 4) : (right ? 4 : 108)+(index/2)*92+tone*52;
            bool down=note[0]<=time;
            if (down) {
                double since=Math.Max(0,time-note[1]);
                if (since<.09 && skin[beams[tone]] is {} beam) Blit(beam,x,line-h,width,h,1-since/.09);
                double impact=time-(note[1]<=time ? note[1] : note[0]);
                if (impact<.15 && skin[explosions[(int)(impact*60)]] is {} burst)
                    Blit(burst,x+(width-burst.Width)/2,line-burst.Height*.72,burst.Width,burst.Height);
                if (note[1]<=time) continue;
            }
            double head=down ? line : Y(note[0]);
            var chip=skin[chips[tone]];
            if (note[1]>note[0]) {
                double tail=Y(note[1]);
                var body=skin[holds[tone][down ? 1+(int)(time*20)%2 : 0]] ?? skin[holds[tone][0]];
                if (body!=null) Blit(body,x,tail,width,head-tail);
                else Box(x,tail,width,head-tail,colors[tone],.75);
                if (skin[ends[tone]] is {} cap) Blit(cap,x,tail-cap.Height,width,cap.Height);
                chip=skin[holdStarts[tone]] ?? chip;
            }
            if (chip!=null) Blit(chip,x,head-chip.Height,width,chip.Height);
            else Box(x,head-15,width,15,colors[tone]);
        }

        double top=h*tuning.Covers[0]/1000,bottom=h*tuning.Covers[1]/1000;
        if (top>0) {
            Box(4,0,w-8,top,dark);
            if (skin["cover"] is {} upper) Texture(upper,4,w-4,4,w-4,0,top,sourceTop:1-top/h);
        }
        if (bottom>0) {
            Box(4,line-bottom,w-8,bottom,dark);
            if (skin["cover"] is {} lower) Texture(lower,4,w-4,4,w-4,line-bottom,line,sourceBottom:bottom/h);
        }
        if (skin["red_line"] is {} rail) Blit(rail,4,line-7,432,7);
        else Box(4,line-5,432,5,colors[2]);
        Present();
    }
}
