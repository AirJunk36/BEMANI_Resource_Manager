using System.Globalization;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;
using Windows.Globalization.NumberFormatting;
using static IIDXResourceViewer.I18n;

namespace IIDXResourceViewer;

internal readonly record struct ChartVisuals(double Lane,double Hud,double Split,uint Tint,uint Clear) {
    internal static readonly ChartVisuals Default=new(0,0,0,0xffffffff,0);
    // Project the translated edge of the backing plane, leaving notes alone.
    internal double LaneCut(double far,double travel,double behind) {
        double end=1/travel,offset=Math.Abs(Lane)*(end-behind);
        double z=Math.Clamp(Lane>0 ? end-offset : behind+offset,behind,1);
        return 1-z/(far+(1-far)*z);
    }
}
internal sealed record ChartCue(double Time,string Name,string Value);

// Store portrait coordinates. Only the UI is relative to the calibrated camera.
internal readonly record struct SdvxTrackScale(double Base,double Min,double Max) {
    internal static readonly SdvxTrackScale Length=new(35.17,35.17*.8,67),Position=new(70.31,70.31*.9,83);
    internal double Percent(double value) => Math.Round(value/Base*100,2,MidpointRounding.AwayFromZero);
    internal double Stored(double percent) {
        double p=Math.Round(percent,2,MidpointRounding.AwayFromZero);
        if (p<=Percent(Min)) return Min;
        if (p>=Percent(Max)) return Max;
        return Base*(p/100);
    }
    internal static double Snapped(double percent) => Math.Abs(percent-100)<=1 ? 100 : percent;
}

internal readonly record struct SdvxCameraView(double Angle,double Tilt,double Deck,double Far,double Width,double Length,double Travel=1) {
    // Neutral projection of the 61 by 755 lane in sdvx_camera.py.
    internal const double WidthRatio=.782268514, VisibleBeats=(3640d-240)/480, Pivot=660d/1920;
    internal static readonly SdvxCameraView Neutral=new(0,0,0,.097928,1,1);
    internal static (double Rail,double Lane) Bounds(double height,double position,double length) =>
        (height*position/100,height*length/100);
}

internal sealed record ChartTimeline(string Layout, double[][] Notes, double[][] Lasers, double[] Bars,
    double[][] Clock, double Reference, int[] Normal, double[][]? Camera=null,double[][]? Visuals=null,
    double[]? Effect_bars=null,ChartCue[]? Cues=null,SdvxCatalog? Stage=null,double[][]? Laser_starts=null,double[]? Chain=null,string? Vox=null,double[][][]? Laser_ends=null,
    double[][]? Spins=null,double[][]? Blackouts=null,double[]? Lead_bars=null,double Play_end=0,double[]? Tail_bars=null,HashSet<double>[]? Fx_sounds=null,
    IidxCatalog? Iidx=null)
{
    public bool Sdvx => Layout=="sdvx";
    // Size the overscan once per chart instead of reallocating the surface
    // on every zoom frame. The deck is rendered on a separate layer.
    internal readonly double MaxLaneLength=Camera is { Length:>0 }
        ? Camera.Max(p=>p.Length>=6 ? Math.Abs(p[5]) : 1) : 1;
    // Linear in song time between the core's tempo and scroll boundaries.
    // Clip before projection so an endpoint beyond the horizon cannot reverse a slope.
    internal static (double Start,double End,double X0,double X1) VisibleLaser(double[] s,double near,double far) {
        double a=s[0],b=s[1],x=s[3],y=s[4];
        if (a>=b || x==y || (a>=near && b<=far)) return (a,b,x,y);
        double lo=Math.Clamp(near,a,b),hi=Math.Clamp(far,lo,b),slope=(y-x)/(b-a);
        return (lo,hi,x+(lo-a)*slope,y-(b-hi)*slope);
    }
    // Use chart time for the 50 ms ON/LP cycle, including paused and exported frames.
    internal static int HeldLaser(double time,bool missed) =>
        missed ? 2 : (Math.Max(0,time)*20+1e-8)%2 < 1 ? 1 : 0;
    private readonly double[][] tempoChanges=Clock.Zip(Clock.Skip(1))
        .Where(p=>Math.Abs(p.First[2]-p.Second[2])>.0001).Select(p=>p.Second).ToArray();
    internal double[]? UpcomingBpm(double time) {
        int low=0,high=tempoChanges.Length;
        while (low<high) {
            int mid=(low+high)/2;
            if (tempoChanges[mid][0]<=time) low=mid+1; else high=mid;
        }
        return low<tempoChanges.Length && tempoChanges[low][0]-time<=2 ? tempoChanges[low] : null;
    }
    public double[] Segment(double value, int field=0) {
        int low=0, high=Clock.Length;
        while (low<high) {
            int mid=(low+high)/2;
            if (Clock[mid][field]<=value) low=mid+1;
            else high=mid;
        }
        return Clock[Math.Max(0,low-1)];
    }
    private (double Lane,double Deck) Turn(double time,SdvxRun? run) {
        if (Spins is not { Length:>0 }) return default;
        int low=0,high=Spins.Length;
        while (low<high) {
            int mid=(low+high)/2;
            if (Spins[mid][0]<=time) low=mid+1;
            else high=mid;
        }
        if (low==0) return default;
        var e=Spins[low-1];
        double t=(time-e[0])/e[1],turns=e[3];
        if (t>=1 || run?.Missed((int)e[2],e[0])==true) return default;
        double sign=Math.Sign(turns);
        double attack=Math.Min(1,20*t);
        double deck=sign*36*attack*attack*(3-2*attack)*(1-t)*Math.Cos(3*Math.PI*t*t);
        if (Math.Abs(turns)<1) return (sign*80*Math.Sin(2.1*Math.PI*t)*(1-t),deck);
        double pivot=Math.Abs(turns)==3 ? .75 : 3d/7;
        if (t<pivot) return (360*turns*t/pivot,deck);
        double u=(t-pivot)/(1-pivot);
        return (sign*30*Math.Sin(1.4*Math.PI*u)*(1-u),deck);
    }
    internal double LaneFade(double time) {
        if (Blackouts!=null) foreach (var w in Blackouts) {
            if (time>=w[0] && time<w[3])
                return Math.Max(0,Math.Max((w[1]-time)/(w[1]-w[0]),(time-w[2])/(w[3]-w[2])));
        }
        return 1;
    }
    public SdvxCameraView View(double time,bool motion,SdvxRun? run=null) {
        if (!motion) return SdvxCameraView.Neutral;
        var roll=Turn(time,run);
        if (Camera is { Length:>0 }) {
            var (a,b,p)=Sample(Camera,time);
            if (a.Length>=6 && b.Length>=6) {
                double Value(int i)=>a[i]+p*(b[i]-a[i]);
                double tilt=Value(2);
                return new(Value(1)+roll.Lane,tilt,tilt+roll.Deck,Value(3),Value(4),Value(5),
                    a.Length>6 && b.Length>6 ? Value(6) : 1);
            }
        }
        return SdvxCameraView.Neutral with { Angle=roll.Lane,Deck=roll.Deck };
    }
    public ChartVisuals Effects(double time,bool enabled) {
        if (!enabled || Visuals is not { Length:>0 }) return ChartVisuals.Default;
        var (a,b,p)=Sample(Visuals,time);
        double Value(int i)=>a[i]+p*(b[i]-a[i]);
        return new(Value(1),Value(2),Value(3),(uint)a[4],(uint)a[5]);
    }
    private static (double[],double[],double) Sample(double[][] path,double time) {
        int low=0,high=path.Length;
        while (low<high) {
            int mid=(low+high)/2;
            if (path[mid][0]<=time) low=mid+1; else high=mid;
        }
        var a=path[Math.Max(0,low-1)]; var b=path[Math.Min(low,path.Length-1)];
        return (a,b,Math.Clamp((time-a[0])/Math.Max(.000001,b[0]-a[0]),0,1));
    }
    public double Beat(double time) {
        var s=Segment(time);
        if (time<0 && s[3]==0) return time*s[2]/60;
        return s[1]+(time-s[0])*s[3];
    }
    public double Seconds(double beat) {
        // A stop has multiple anchors on the same beat. Use the last one.
        var s=Segment(beat,1);
        if (beat<0 && s[3]==0) return beat*60/s[2];
        return s[3]>0 ? s[0]+(beat-s[1])/s[3] : double.PositiveInfinity;
    }
}

internal enum SpeedMode { NHS, FHS, Classic, Lane, Direct }

internal sealed record SdvxDisplay(int Judgment=1,int Track=0,bool Combo=true,bool Ready=false,
    bool ShowInfo=true,bool ShowSpeed=true,bool ShowJacket=true,bool Late=false,
    string Gauge="effective",bool Ars=false,bool AutoGauge=true,bool Ending=false,int Score=3,int RandomMode=0,
    bool ShowHud=true,bool ShowJudgment=true,int JudgmentPosition=3,bool Immersive=false,
    int Timing=1,int Milliseconds=1,bool InvertTiming=false,bool NextBpm=true,int Rank=1,bool ShowRail=true)
{
    internal SdvxWeights Weights { get; init; }=SdvxWeights.Default;
}

// Discover supported frames from the active HUD. Older editions can still
// preview the ARS transition even when they lack a dedicated ARS border.
internal static class SdvxRate
{
    internal static readonly string[] Ordered=["effective","excessive","maxxive","permissive","blastive","hexative","divine","variative"];
    internal static string[] Available(Func<string,bool> hasSprite) =>
        Ordered.Where(id=>hasSprite("gauge_"+id) && hasSprite("gauge_fill_"+id)).ToArray();
    internal static bool SupportsArs(string name) => name is "excessive" or "maxxive";
    internal static string Percentage(double value,int version) {
        int hp=(int)(Math.Clamp(value,0,100)*100+1e-7);
        if (version<6 || hp==10000) return (hp/100).ToString(CultureInfo.InvariantCulture);
        return hp<1000 ? FormattableString.Invariant($"{hp/100}.{hp%100:D2}")
                       : FormattableString.Invariant($"{hp/100}.{hp/10%10}");
    }
    internal static string Title(string name) => name switch {
        ""=>English ? "Off" : "关闭",
        "excessive"=>Tr("EXCESSIVE RATE（挑战）"),
        "permissive"=>Tr("PERMISSIVE RATE（段位）"),
        _=>name.ToUpperInvariant()+" RATE"
    };
    internal static int Automatic(string name,int count,int total) =>
        name!="effective" ? 100 : total>0 ? (int)Math.Clamp(count*1000d/(7d*total),0,100) : 0;
    internal static bool Cleared(string name,int value) =>
        name is "" or "effective" ? value>=70 : value>0;
    internal static string Result(SdvxDisplay style,string name,int value,IReadOnlyDictionary<string,double>? clips) {
        if (!Cleared(name,value)) return "crash";
        if (!style.AutoGauge || clips is null) return "complete";
        var rank=style.Judgment switch { 0=>"ultimate",2=>"perfect_s",_=>"perfect" };
        if (rank=="perfect_s" && !clips.ContainsKey(rank)) rank="perfect";
        return clips.ContainsKey(rank) ? rank : "complete";
    }
    internal static string Resolve(string name,string[] available) =>
        name=="" || available.Contains(name) ? name : available.FirstOrDefault() ?? "";
}

internal static class LaserPalette
{
    internal static readonly uint[] Colors=[0xff05ceff,0xffff239f,0xff58e737,0xffffcd21];
    private static readonly string FilePath=Path.Combine(Path.GetDirectoryName(LanguagePreference.FilePath)!,"lasers.txt");
    private static readonly bool Testing=Environment.GetEnvironmentVariable("IIDX_TEST_REPORT_DIR") is not null;
    internal static bool TrackMotion { get; private set; }=true;
    internal static bool ChartVisuals { get; private set; }=true;
    internal static StageSelection Stage { get; private set; }=new();
    internal static readonly int[] NoticeOptions=[0,-1,250,400,500,600,750,1000,1500];
    internal static int NoticeMS { get; private set; }
    internal static SdvxDisplay Display { get; private set; }=new();
    private static int[] selected=Load();

    private static int[] Load() {
        if (!Testing) {
            try {
                var pair=File.ReadAllText(FilePath).Split(',');
                if (pair.Length>=3) TrackMotion=pair[2]!="0";
                if (pair.Length>=4) ChartVisuals=pair[3]!="0";
                if (pair.Length>=8) Stage=new(pair[4]!="0",pair[5]!="0",pair[6]!="0",Deck:pair[7]);
                if (pair.Length>=9 && int.TryParse(pair[8],out int ms) && NoticeOptions.Contains(ms)) NoticeMS=ms;
                if (pair.Length>=16 && int.TryParse(pair[9],out int judgment) && (uint)judgment<4 &&
                    int.TryParse(pair[10],out int track) && (uint)track<6)
                    Display=new(judgment,track,pair[11]!="0",pair[12]=="1",pair[13]!="0",pair[14]!="0",pair[15]!="0",pair.Length>16 && pair[16]=="1");
                if (pair.Length>=20 && (pair[17]=="" || SdvxRate.Ordered.Contains(pair[17])))
                    Display=Display with { Gauge=pair[17],Ars=pair[18]=="1",AutoGauge=pair[19]!="0",
                        Ending=pair.Length>20 && pair[20]=="1" };
                if (pair.Length>=24 && int.TryParse(pair[21],out int score) && (uint)score<4 &&
                    int.TryParse(pair[22],out int random) && (uint)random<6)
                    Display=Display with { Score=score==1 ? 3 : score,RandomMode=random,Weights=SdvxWeights.Parse(pair[23]) };
                if (pair.Length>=27 && int.TryParse(pair[26],out int position) && position is >=1 and <=5)
                    Display=Display with { ShowHud=pair[24]!="0",ShowJudgment=pair[25]!="0",JudgmentPosition=position,Immersive=pair.Length>27 && pair[27]=="1" };
                if (pair.Length>=33 && int.TryParse(pair[28],out int timing) && timing is >=0 and <=2 &&
                    int.TryParse(pair[29],out int offset) && offset is >=0 and <=2 &&
                    int.TryParse(pair[32],out int rank) && rank is >=1 and <=5)
                    Display=Display with {Timing=timing,Milliseconds=offset,InvertTiming=pair[30]=="1",NextBpm=pair[31]!="0",Rank=rank};
                if (pair.Length>33) Display=Display with { ShowRail=pair[33]!="0" };
                if (pair.Length>=2 && int.TryParse(pair[0],out int left) && int.TryParse(pair[1],out int right)
                    && (uint)left<Colors.Length && (uint)right<Colors.Length) return [left,right];
            } catch (IOException) { }
              catch (UnauthorizedAccessException) { }
        }
        return [0,1];
    }

    internal static int[] Recall() => [..selected];

    internal static void Save(ChartTuning value) => Save(value.Lasers,value.TrackMotion,value.ChartVisuals,value.Stage,value.NoticeMS,value.Display);
    internal static void Save(int[] pair,bool motion=true,bool effects=true,StageSelection? scene=null,int noticeMS=0,SdvxDisplay? display=null) {
        display??=new();
        var stage=(scene ?? new StageSelection()) with { Scene="",Actor="",Version=0 };
        if (selected.AsSpan().SequenceEqual(pair) && TrackMotion==motion && ChartVisuals==effects && Stage==stage && NoticeMS==noticeMS && Display==display) return;
        TrackMotion=motion; ChartVisuals=effects; Stage=stage; NoticeMS=noticeMS; Display=display;
        selected=[..pair];
        if (Testing) return;
        try {
            Directory.CreateDirectory(Path.GetDirectoryName(FilePath)!);
            File.WriteAllText(FilePath,string.Join(",",pair[0],pair[1],motion ? 1 : 0,effects ? 1 : 0,
                stage.Background ? 1 : 0,stage.Live2D ? 1 : 0,stage.Nemsys ? 1 : 0,stage.Deck,NoticeMS,
                display.Judgment,display.Track,display.Combo ? 1 : 0,display.Ready ? 1 : 0,display.ShowInfo ? 1 : 0,
                display.ShowSpeed ? 1 : 0,display.ShowJacket ? 1 : 0,display.Late ? 1 : 0,
                display.Gauge,display.Ars ? 1 : 0,display.AutoGauge ? 1 : 0,display.Ending ? 1 : 0,
                display.Score,display.RandomMode,display.Weights.Save(),
                display.ShowHud ? 1 : 0,display.ShowJudgment ? 1 : 0,display.JudgmentPosition,display.Immersive ? 1 : 0,
                display.Timing,display.Milliseconds,display.InvertTiming ? 1 : 0,display.NextBpm ? 1 : 0,display.Rank,display.ShowRail ? 1 : 0));
        } catch (IOException) { }
          catch (UnauthorizedAccessException) { }
    }
}

internal sealed class ChartTuning(string layout)
{
    public SpeedMode Mode = layout=="sdvx" ? SpeedMode.Lane : SpeedMode.FHS;
    public string Side = layout=="dp" ? "DP" : "1P";
    public bool IidxUI=true, IidxGraphInside;
    public string? IidxSlot,IidxSource;
    public IidxStyle IidxStyle=new();
    public IidxTarget Goal1=new("EX"), Goal2=new("AAA");
    public int[] Lasers { get; private set; } = layout=="sdvx" ? LaserPalette.Recall() : [];
    public bool TrackMotion=layout=="sdvx" && LaserPalette.TrackMotion;
    public bool ChartVisuals=layout=="sdvx" && LaserPalette.ChartVisuals;
    public StageSelection Stage=LaserPalette.Stage;
    public int NoticeMS=LaserPalette.NoticeMS;
    public SdvxDisplay Display=LaserPalette.Display;
    public int GaugeValue=100;
    public int RunSeed=Random.Shared.Next(1,int.MaxValue);
    public SdvxProfile Profile=new();
    internal ChartTuning Snapshot() {
        var copy=(ChartTuning)MemberwiseClone();
        copy.Lasers=[..Lasers]; copy.Covers=[..Covers]; copy.Left=[..Left]; copy.Right=[..Right];
        return copy;
    }
    internal bool ApplyArs() {
        if (!Display.Ars || Display.AutoGauge || GaugeValue>0 || !SdvxRate.SupportsArs(Display.Gauge)) return false;
        Display=Display with { Gauge=Display.Gauge=="maxxive" ? "excessive" : "effective" };
        return true;
    }
    public double TrackPosition=SdvxTrackScale.Position.Base,TrackLength=SdvxTrackScale.Length.Base,DeckSize=100,ActorSize=100,ActorOffset;
    public string? StageSong;
    public void MatchStage(SdvxCatalog? data) {
        if (StageSong!=data?.Audio) Stage=Stage with { Scene="",Actor="" };
        Stage=Stage.Validate(data);
        StageSong=data?.Audio;
    }
    public int Level=18;
    public double Green=300, Manual=3, Lane=6;
    public double? Anchor;
    public int[] Covers { get; private set; } = [0,0,0];
    public int[] Left { get; private set; } = layout=="sdvx" ? [1,2,3,4] : [1,2,3,4,5,6,7];
    public int[] Right { get; private set; } = [1,2,3,4,5,6,7];
    private double Visible => (1000-Covers[0]-Covers[1]-Covers[2])/1000d;
    public int Limit(int index) => layout=="sdvx" ? 0 : 999-Covers.Sum()+Covers[index];
    public void SetCover(int index,int value) => Covers[index]=Math.Clamp(value,0,Limit(index));
    public double Speed(ChartTimeline data) => Mode switch {
        SpeedMode.NHS => 174000/(data.Normal[Level-1]*data.Reference),
        SpeedMode.FHS => Math.Clamp(174000*Visible/(Green*(Anchor ?? data.Reference)),0.01,10),
        SpeedMode.Lane => Lane*100/data.Reference,
        _ => Manual
    };
    public double Readout(ChartTimeline data,double bpm) {
        double product=Speed(data)*bpm;
        return data.Sdvx ? product/100 : Math.Round(174000*Visible/product,MidpointRounding.AwayFromZero);
    }
    public void SetGreen(double target,double bpm) {
        Mode=SpeedMode.FHS; Anchor=bpm; Green=Math.Clamp(Math.Round(target),1,9999);
    }
    public void SetSpeed(double multiplier,double bpm) {
        double rate=Mode==SpeedMode.Direct ? Math.Clamp(multiplier,.5,8) : Math.Clamp(multiplier,.01,10);
        if (Mode==SpeedMode.FHS) { Anchor=bpm; Green=174000*Visible/(rate*bpm); }
        else Manual=rate;
    }
    public int[] Columns() {
        if (layout=="sdvx") return Left.Select(x=>x-1).ToArray();
        if (layout=="sp") return Side=="2P" ? [..Left,0] : [0,..Left];
        var p2=Right.Select(x=>x+7);
        return Side switch { "1P"=>[0,..Left],"2P"=>[..p2,15],_=>[0,..Left,..p2,15] };
    }
}

internal sealed partial class ChartOptions : StackPanel
{
    private readonly ChartTimeline data;
    private readonly Action<bool> redraw;
    private readonly ComboBox mode = new() { Width=144,Tag="data" };
    private readonly ComboBox side = new() { Width=84,Tag="data" };
    private readonly StackPanel speedRow = new();
    private readonly StackPanel order = new() { Spacing=6 };
    private readonly List<Action> updates=[];
    private readonly TextBlock live = Label("");
    private readonly TextBox green = new() { Width=86,MaxLength=4,IsSpellCheckEnabled=false,IsTextPredictionEnabled=false };
    private bool syncing, enteringGreen;
    private readonly List<Action> paletteUpdates=[];
    private Action<string[]>? updateRates;
    internal void SetRates(string[] names) => updateRates?.Invoke(names);
    private double bpm;
    internal ChartTuning Value { get; private set; }
    internal ComboBox ModeChoice => mode;
    internal ComboBox SideChoice => side;
    internal ComboBox? IidxChoice { get; private set; }
    internal CheckBox? IidxSwitch { get; private set; }
    internal TextBox Green => green;

    private static TextBlock Label(string text) => new() { Text=text,VerticalAlignment=VerticalAlignment.Center,FontSize=12 };
    private static StackPanel Row(params UIElement[] children) {
        var panel=new StackPanel { Orientation=Orientation.Horizontal, Spacing=6 };
        foreach (var child in children) panel.Children.Add(child);
        return panel;
    }
    private static Button Command(string text,Action action) {
        var button=new Button { Content=text,FontSize=12,Padding=new Thickness(8,5,8,5) };
        button.Click += (_,_)=>action();
        return button;
    }

    public ChartOptions(ChartTimeline data,ChartTuning tuning,double bpm,Action<bool> redraw,CheckBox? audioFX=null,Action? closePreview=null) {
        this.data=data; Value=tuning; this.bpm=bpm; this.redraw=redraw;
        Width=data.Sdvx ? 216 : 354; Spacing=data.Sdvx ? 5 : 9;
        Background=new SolidColorBrush(Windows.UI.Color.FromArgb(255,31,34,43));
        var title=Label(Tr("谱面设置")); title.FontSize=16; title.Width=data.Sdvx ? 141 : 124;
        live.Width=146; live.Tag="data";
        if (data.Sdvx) {
            mode.Width=216;
            Children.Add(Row(title,Command(Tr("重置"),Reset)));
            if (closePreview is not null) Children.Add(Command(Tr("关闭谱面预览"),closePreview));
        }
        else Children.Add(Row(title,live,Command(Tr("重置"),Reset)));
        if (!data.Sdvx && data.Iidx?.Themes is { Length:>0 } themes) {
            var show=IidxSwitch=new CheckBox { Content=Tr("游戏界面"),MinWidth=100 };
            var choice=IidxChoice=new ComboBox { Width=242,Tag="data",FontSize=12,
                ItemsSource=themes.Select((item,i)=>i==0 ? $"{Tr("自动")} · {item.Label}" : item.Label).ToArray() };
            AutomationProperties.SetName(choice,Tr("界面版本"));
            void Show() {
                show.IsChecked=choice.IsEnabled=Value.IidxUI;
                choice.SelectedIndex=Math.Max(0,Array.FindIndex(themes,t=>t.Slot==Value.IidxSlot));
            }
            Show(); paletteUpdates.Add(Show);
            void Toggle(object sender,RoutedEventArgs e) {
                if (syncing) return;
                Value.IidxUI=choice.IsEnabled=show.IsChecked==true;
                redraw(false);
            }
            show.Checked+=Toggle; show.Unchecked+=Toggle;
            choice.SelectionChanged+=(_,_)=>{
                if (syncing || choice.SelectedIndex<0) return;
                Value.IidxSlot=choice.SelectedIndex==0 ? null : themes[choice.SelectedIndex].Slot;
                redraw(false);
            };
            Children.Add(Row(show,choice));
            IidxOptions(data.Iidx,show,choice);
        }
        mode.ItemsSource=data.Sdvx ? new[] { "LANE SPEED","HI-SPEED" } : new[] { "NHS","FHS","CLASSIC" };
        side.ItemsSource=data.Layout=="dp" ? new[] { "1P","DP","2P" } : new[] { "1P","2P" };
        AutomationProperties.SetName(mode,Tr("调速模式"));
        AutomationProperties.SetName(side,Tr("侧别"));
        var controls=Row(mode);
        if (!data.Sdvx) {
            controls.Children.Add(side);
            controls.Children.Add(Command("−0.5",()=>Nudge(-.5)));
            controls.Children.Add(Command("+0.5",()=>Nudge(.5)));
        }
        Children.Add(controls); Children.Add(speedRow);
        if (!data.Sdvx) {
            var caption=Label(Tr("绿字"));
            caption.Foreground=new SolidColorBrush(Windows.UI.Color.FromArgb(255,102,224,138));
            AutomationProperties.SetName(green,caption.Text);
            var relock=Command(Tr("重新锁定"),()=>CommitGreen(Value.Green));
            ToolTipService.SetToolTip(relock,Tr("按当前 BPM 恢复目标绿字"));
            Children.Add(Row(caption,green,relock));
            green.GettingFocus += (_,_)=>enteringGreen=true;
            green.GotFocus += (_,_)=>green.SelectAll();
            green.LostFocus += (_,_)=>{ enteringGreen=false; SubmitGreen(); };
            green.KeyDown += (_,args)=>{
                if (args.Key!=Windows.System.VirtualKey.Enter) return;
                SubmitGreen(); green.SelectAll(); args.Handled=true;
            };
            updates.Add(()=>{
                relock.IsEnabled=Value.Mode==SpeedMode.FHS;
                for (int i=2;i<controls.Children.Count;i++) ((Button)controls.Children[i]).IsEnabled=relock.IsEnabled;
            });
        } else {
            TrackControl(Tr("轨道长度"),SdvxTrackScale.Length,()=>Value.TrackLength,v=>Value.TrackLength=v);
            TrackControl(Tr("轨道位置"),SdvxTrackScale.Position,()=>Value.TrackPosition,v=>Value.TrackPosition=v);
            Effects(audioFX);
            Children.Add(Palette(0,Tr("左激光")));
            Children.Add(Palette(1,Tr("右激光")));
        }
        string[] names=data.Sdvx ? [] : ["SUDDEN+","HIDDEN+","LIFT"];
        foreach (int i in Enumerable.Range(0,names.Length)) {
            var cover=Number(names[i],0,999,1,()=>Value.Covers[i],v=>Value.SetCover(i,(int)v));
            Children.Add(cover);
        }
        Children.Add(Row(Label(Tr("轨道顺序")),Label(Tr("点两个键交换"))));
        Children.Add(order);
        mode.SelectionChanged += (_,_)=>{
            if (syncing || mode.SelectedIndex<0) return;
            Value.Mode=(SpeedMode)(mode.SelectedIndex+(data.Sdvx ? 3 : 0)); Rebuild(false);
        };
        side.SelectionChanged += (_,_)=>{
            if (!syncing && side.SelectedItem is string name) { Value.Side=name; BuildOrder(); redraw(true); }
        };
        Rebuild();
    }

    private ToggleSwitch Flag(string name,string help,Func<bool> get,Action<bool> set) {
        var flag=new ToggleSwitch { OnContent=Tr(name),OffContent=Tr(name),MinWidth=0,
            IsOn=get(),MinHeight=26,Height=30,FontSize=13 };
        AutomationProperties.SetName(flag,Tr(name));
        ToolTipService.SetToolTip(flag,Tr(help));
        flag.Toggled+=(_,_)=>{
            if (syncing || flag.IsOn==get()) return;
            set(flag.IsOn);
            LaserPalette.Save(Value);
            redraw(false);
        };
        paletteUpdates.Add(()=>flag.IsOn=get());
        return flag;
    }

    private void RateSettings() {
        var choices=new ComboBox { Width=216,MinHeight=28,FontSize=12,Tag="data" };
        AutomationProperties.SetName(choices,Tr("血条"));
        var automatic=Flag("自动血量","自动血量",()=>Value.Display.AutoGauge,
            on=>Value.Display=Value.Display with { AutoGauge=on });
        var ars=Flag("ARS","ARS",()=>Value.Display.Ars,on=>{
            Value.Display=Value.Display with { Ars=on };
            Value.ApplyArs();
        });
        var amount=Number(Tr("血量")+" (%)",0,100,1,()=>Value.GaugeValue,v=>{
            Value.GaugeValue=(int)v;
            if (Value.ApplyArs()) LaserPalette.Save(Value);
        });
        var group=new StackPanel { Visibility=Visibility.Collapsed,Spacing=4 };
        group.Children.Add(Label(Tr("血条")));
        group.Children.Add(choices);
        var rank=new ComboBox { Width=216,MinHeight=28,FontSize=12,Tag="data",
            ItemsSource=new[]{"RANK I","RANK II","RANK III","RANK IV","RANK V"} };
        AutomationProperties.SetName(rank,"VARIATIVE RATE RANK");
        rank.SelectionChanged+=(_,_)=>{
            if (syncing || rank.SelectedIndex<0 || rank.SelectedIndex+1==Value.Display.Rank) return;
            Value.Display=Value.Display with { Rank=rank.SelectedIndex+1 };
            LaserPalette.Save(Value);
            redraw(false);
        };
        group.Children.Add(rank);
        group.Children.Add(ars);
        group.Children.Add(automatic);
        group.Children.Add(amount);
        Children.Add(group);
        string[] available=[];
        var items=new Dictionary<string,ComboBoxItem>();
        void Refresh() {
            bool before=syncing;
            syncing=true;
            string name=SdvxRate.Resolve(Value.Display.Gauge,available);
            choices.SelectedItem=items.GetValueOrDefault(name);
            rank.SelectedIndex=Value.Display.Rank-1;
            rank.Visibility=name=="variative" ? Visibility.Visible : Visibility.Collapsed;
            ars.Visibility=SdvxRate.SupportsArs(name) ? Visibility.Visible : Visibility.Collapsed;
            automatic.Visibility=name!="" ? Visibility.Visible : Visibility.Collapsed;
            amount.Visibility=name!="" && !Value.Display.AutoGauge ? Visibility.Visible : Visibility.Collapsed;
            syncing=before;
        }
        updateRates=names=>{
            if (ReferenceEquals(names,available)) return;
            available=names;
            group.Visibility=names.Length==0 ? Visibility.Collapsed : Visibility.Visible;
            var before=syncing;
            syncing=true;
            choices.Items.Clear(); items.Clear();
            bool special=false;
            foreach (var name in names.Prepend("")) {
                if (!special && name is not ("" or "effective" or "excessive" or "maxxive")) {
                    choices.Items.Add(new ComboBoxItem { Content=Tr("特殊血条"),IsEnabled=false,FontSize=11 });
                    special=true;
                }
                var text=SdvxRate.Title(name);
                var item=new ComboBoxItem { Content=text,Tag=name,FontSize=text.Length>26 ? 10 : 12 };
                ToolTipService.SetToolTip(item,text);
                items[name]=item;
                choices.Items.Add(item);
            }
            Refresh();
            syncing=before;
        };
        updates.Add(Refresh);
        choices.SelectionChanged+=(_,_)=>{
            if (syncing || choices.SelectedItem is not ComboBoxItem { Tag:string name } || Value.Display.Gauge==name) return;
            Value.Display=Value.Display with { Gauge=name };
            if (name!="" && name!="effective") Value.GaugeValue=100;
            LaserPalette.Save(Value);
            Sync(); redraw(false);
        };
        automatic.Toggled+=(_,_)=>{ if (!syncing) Sync(); };
        ars.Toggled+=(_,_)=>{ if (!syncing) Refresh(); };
    }

    private StackPanel CustomWeights() {
        var panel=new StackPanel { Spacing=3 };
        panel.Children.Add(Label(Tr("判定概率")+" (%)"));
        string[] captions=[Tr("大P"),Tr("小P"),"NEAR","ERROR"];
        var refresh=new Action[4];
        bool changing=false;
        void SyncWeights() {
            changing=true;
            foreach (var action in refresh) action();
            changing=false;
        }
        foreach (int index in Enumerable.Range(0,4)) {
            string caption=captions[index];
            var enabled=new CheckBox { Content=caption,MinWidth=0,Width=94,FontSize=10 };
            var input=new NumberBox { Width=61,MinWidth=0,Minimum=0,Maximum=100,SmallChange=1,FontSize=12,
                NumberFormatter=new DecimalFormatter { IntegerDigits=1,FractionDigits=0,IsGrouped=false } };
            AutomationProperties.SetName(input,caption+" (%)");
            var actual=Label("");
            actual.Width=48; actual.TextAlignment=TextAlignment.Right;
            double previous=25;
            void Set(double amount) {
                if (changing || syncing) return;
                var weights=Value.Display.Weights.With(index,amount);
                bool changed=Value.Display.Weights!=weights;
                Value.Display=Value.Display with { Weights=weights };
                SyncWeights();
                if (changed) { LaserPalette.Save(Value); redraw(false); }
            }
            enabled.Checked+=(_,_)=>Set(previous);
            enabled.Unchecked+=(_,_)=>Set(0);
            input.ValueChanged+=(_,args)=>Set(args.NewValue);
            refresh[index]=()=>{
                var weights=Value.Display.Weights;
                double value=weights.Values[index];
                if (value>0) previous=value;
                enabled.IsChecked=input.IsEnabled=value>0;
                if (input.Value!=value) input.Value=value;
                actual.Text=$"{100*value/weights.Sum:0.#}%";
            };
            panel.Children.Add(Row(enabled,input,actual));
        }
        paletteUpdates.Add(SyncWeights);
        SyncWeights();
        return panel;
    }

    private void Effects(CheckBox? audioFX) {
        Children.Add(Flag("轨道特效","旋转、倾斜和缩放",()=>Value.TrackMotion,v=>Value.TrackMotion=v));
        var visual=Flag("谱面特效","键光、轨道分离、颜色和小节线",()=>Value.ChartVisuals,v=>Value.ChartVisuals=v);
        var effects=Row(visual);
        if (data.Cues is { Length:>0 } cues) {
            var info=new Button { Content=new FontIcon { Glyph="\uE946",FontSize=14 },MinWidth=0,Padding=new(5) };
            AutomationProperties.SetName(info,Tr("演出指令"));
            ToolTipService.SetToolTip(info,Tr("演出指令"));
            var list=new Flyout();
            list.Opening+=(_,_)=>list.Content=new ListView { Width=320, MaxHeight=240,SelectionMode=ListViewSelectionMode.None,
                ItemsSource=cues.Select(c=>$"{(int)c.Time/60}:{c.Time%60:00.00}   {c.Name}   {c.Value}").ToArray() };
            list.Closed+=(_,_)=>list.Content=null;
            info.Flyout=list;
            effects.Children.Add(info);
        }
        Children.Add(effects);
        if (data.Visuals?.Any(row=>row[2]!=0)==true) {
            var immersive=Flag("沉浸式Live2D","按谱面指令暂时隐藏游戏信息",()=>Value.Display.Immersive,
                v=>Value.Display=Value.Display with { Immersive=v });
            void SyncScene() => immersive.Visibility=Value.ChartVisuals ? Visibility.Visible : Visibility.Collapsed;
            SyncScene(); paletteUpdates.Add(SyncScene);
            visual.Toggled+=(_,_)=>SyncScene();
            Children.Add(immersive);
        }
        if (data.Laser_starts?.Any(x=>x.Length!=0)==true) {
            var leads=LaserPalette.NoticeOptions;
            var hint=new ComboBox { MinWidth=108,MinHeight=28,FontSize=12,Tag="data",
                ItemsSource=leads.Select(ms=>ms switch { 0=>Tr("自动"), -1=>Tr("关闭提示"), _=>$"{ms} ms" }).ToArray(),
                SelectedIndex=Array.IndexOf(leads,Value.NoticeMS) };
            AutomationProperties.SetName(hint,Tr("旋钮提示"));
            var line=Row(Label(Tr("旋钮提示")),hint);
            void SyncHint() {
                line.Visibility=Value.ChartVisuals ? Visibility.Visible : Visibility.Collapsed;
                hint.SelectedIndex=Array.IndexOf(leads,Value.NoticeMS);
            }
            SyncHint(); paletteUpdates.Add(SyncHint);
            visual.Toggled+=(_,_)=>SyncHint();
            hint.SelectionChanged+=(_,_)=>{
                if (syncing || hint.SelectedIndex<0) return;
                Value.NoticeMS=leads[hint.SelectedIndex];
                LaserPalette.Save(Value);
                redraw(false);
            };
            Children.Add(line);
        }
        if (audioFX is not null) {
            var audio=new ToggleSwitch { OnContent=Tr("谱面音效"),OffContent=Tr("谱面音效"),MinWidth=0,
                MinHeight=26,Height=30,FontSize=13 };
            AutomationProperties.SetName(audio,Tr("谱面音效"));
            ToolTipService.SetToolTip(audio,Tr("FX 键和激光音效"));
            audio.SetBinding(ToggleSwitch.IsOnProperty,new Microsoft.UI.Xaml.Data.Binding { Source=audioFX,
                Path=new PropertyPath("IsChecked"), Mode=Microsoft.UI.Xaml.Data.BindingMode.TwoWay });
            audio.SetBinding(Control.IsEnabledProperty,new Microsoft.UI.Xaml.Data.Binding { Source=audioFX,Path=new PropertyPath("IsEnabled") });
            Children.Add(audio);
        }
        StackPanel Choice(string caption,string[] names,Func<int> get,Action<int> set) {
            var combo=new ComboBox { MinHeight=28,FontSize=12,Width=216,Tag="data",ItemsSource=names,SelectedIndex=get() };
            AutomationProperties.SetName(combo,Tr(caption));
            paletteUpdates.Add(()=>combo.SelectedIndex=get());
            combo.SelectionChanged+=(_,_)=>{
                if (syncing || combo.SelectedIndex<0 || combo.SelectedIndex==get()) return;
                set(combo.SelectedIndex);
                LaserPalette.Save(Value);
                redraw(false);
            };
            var box=new StackPanel { Spacing=4 };
            box.Children.Add(Label(Tr(caption)));
            box.Children.Add(combo);
            Children.Add(box);
            return box;
        }
        if (data.Stage?.Themes.Length>0 || !string.IsNullOrWhiteSpace(data.Vox)) {
            Children.Add(Flag("判定线","判定线",()=>Value.Display.ShowRail,v=>Value.Display=Value.Display with { ShowRail=v }));
            var judge=Flag("显示判定","显示判定",()=>Value.Display.ShowJudgment,v=>Value.Display=Value.Display with { ShowJudgment=v });
            Children.Add(judge);
            var slot=Choice("判定位置",["OFF","LOWER","NORMAL","UPPER","UPPER+"],()=>Value.Display.JudgmentPosition-1,
                i=>Value.Display=Value.Display with { JudgmentPosition=i+1 });
            string[] ranges=[Tr("关闭显示"),Tr("CRITICAL 及以下"),Tr("NEAR 及以下")];
            var words=Choice("EARLY / LATE",ranges,()=>Value.Display.Timing,
                i=>Value.Display=Value.Display with { Timing=i });
            var offset=Choice("±ms",ranges,()=>Value.Display.Milliseconds,
                i=>Value.Display=Value.Display with { Milliseconds=i });
            var reverse=Flag("互换早晚颜色","互换早晚颜色",()=>Value.Display.InvertTiming,
                on=>Value.Display=Value.Display with { InvertTiming=on });
            Children.Add(reverse);
            void SyncSlot() => slot.Visibility=words.Visibility=offset.Visibility=reverse.Visibility=
                Value.Display.ShowJudgment ? Visibility.Visible : Visibility.Collapsed;
            judge.Toggled+=(_,_)=>SyncSlot();
            SyncSlot(); paletteUpdates.Add(SyncSlot);
            var kind=Choice("判定",["NEAR","CRITICAL","S-CRITICAL",Tr("随机判定")],()=>Value.Display.Judgment,
                i=>Value.Display=Value.Display with { Judgment=i });
            var timing=Choice("NEAR",["EARLY","LATE"],()=>Value.Display.Late ? 1 : 0,
                i=>Value.Display=Value.Display with { Late=i==1 });
            var random=Choice("随机模式",["UC","PUC","S-PUC",Tr("随机 Clear"),Tr("随机 Crash"),Tr("自定义")],
                ()=>Value.Display.RandomMode,i=>Value.Display=Value.Display with { RandomMode=i });
            var weights=CustomWeights();
            var reroll=Command(Tr("重抽"),()=>{
                Value.RunSeed=Random.Shared.Next(1,int.MaxValue);
                redraw(false);
            });
            Children.Add(weights); Children.Add(reroll);
            void ShowJudgmentOptions() {
                bool mixed=Value.Display.Judgment==3;
                timing.Visibility=Value.Display.Judgment==0 ? Visibility.Visible : Visibility.Collapsed;
                random.Visibility=reroll.Visibility=mixed ? Visibility.Visible : Visibility.Collapsed;
                weights.Visibility=mixed && Value.Display.RandomMode==5 ? Visibility.Visible : Visibility.Collapsed;
            }
            ((ComboBox)kind.Children[1]).SelectionChanged+=(_,_)=>ShowJudgmentOptions();
            ((ComboBox)random.Children[1]).SelectionChanged+=(_,_)=>ShowJudgmentOptions();
            ShowJudgmentOptions(); paletteUpdates.Add(ShowJudgmentOptions);
            Choice("分数",[Tr("关闭分数"),Tr("EX分数"),Tr("普通 + EX")],
                ()=>Value.Display.Score switch { 0=>0,2=>1,_=>2 },
                i=>Value.Display=Value.Display with { Score=i==0 ? 0 : i+1 });
            Children.Add(Flag("COMBO","COMBO",()=>Value.Display.Combo,
                v=>Value.Display=Value.Display with { Combo=v }));
            Children.Add(Flag("准备动画","准备动画",()=>Value.Display.Ready,
                v=>Value.Display=Value.Display with { Ready=v }));
            Children.Add(Flag("结束动画","结束动画",()=>Value.Display.Ending,
                v=>Value.Display=Value.Display with { Ending=v }));
        }
        if (data.Stage is not { } catalog) return;
        if (catalog.Themes.Length!=0) {
            string Describe(SdvxTheme theme,int index) =>
                $"SDVX {theme.Id}" + (index==0 ? " · "+Tr("最新") : "") + (theme.Lane_only ? " · "+Tr("仅轨道") : "");
            var versions=new ComboBox { Width=216,Tag="data",FontSize=12,MinHeight=28,
                ItemsSource=catalog.Themes.Select(Describe).ToArray() };
            AutomationProperties.SetName(versions,Tr("界面版本"));
            void SelectVersion() => versions.SelectedIndex=Math.Max(0,Array.FindIndex(catalog.Themes,e=>e.Id==Value.Stage.Version));
            SelectVersion(); paletteUpdates.Add(SelectVersion);
            versions.SelectionChanged+=(_,_)=>{
                int index=versions.SelectedIndex;
                if (syncing || index<0) return;
                Value.Stage=Value.Stage with { Version=index==0 ? 0 : catalog.Themes[index].Id };
                refreshProfile?.Invoke();
                redraw(false);
            };
            Children.Add(Flag("游戏界面","游戏界面",()=>Value.Display.ShowHud,v=>Value.Display=Value.Display with { ShowHud=v }));
            Children.Add(Label(Tr("界面版本"))); Children.Add(versions);
            RateSettings();
            Choice("曲目模式",["INFINITY TRACK","1st TRACK","2nd TRACK","3rd TRACK","FINAL TRACK","EX TRACK"],()=>Value.Display.Track,
                i=>{ Value.Display=Value.Display with { Track=i }; refreshProfile?.Invoke(); });
            Children.Add(Flag("曲目信息","曲目信息",()=>Value.Display.ShowInfo,
                v=>Value.Display=Value.Display with { ShowInfo=v }));
            Children.Add(Flag("曲绘和难度","曲绘和难度",()=>Value.Display.ShowJacket,
                v=>Value.Display=Value.Display with { ShowJacket=v }));
            Children.Add(Flag("速度面板","BPM / LANE-SPEED",()=>Value.Display.ShowSpeed,
                v=>Value.Display=Value.Display with { ShowSpeed=v }));
            Children.Add(Flag("BPM 变更预告","BPM 变更预告",()=>Value.Display.NextBpm,
                v=>Value.Display=Value.Display with { NextBpm=v }));
            PlayerSettings(catalog);
        }
        void Asset(string title,string[] names,string match,Func<bool> enabled,Action<bool> set,
                   Func<string> get,Action<string> choose,bool version=false) {
            var flag=Flag(title,title,enabled,set);
            flag.IsEnabled=names.Length!=0 || (version && catalog.Themes.Any(t=>t.Has_controller));
            Children.Add(flag);
            if (names.Length==0) return;
            string automatic=match=="" ? Tr("未匹配，可手选") : Tr(version ? "版本默认" : "自动匹配");
            string LabelFor(string n) => version && catalog.Deck_titles?.TryGetValue(n,out var label)==true
                ? label : Path.GetFileName(n).Replace(".model3.json","");
            string Hint(string n) => n=="" ? match : version ? LabelFor(n)+" · "+n : n;
            var combo=new ComboBox { Width=216,Tag="data",FontSize=12,MinHeight=28,
                ItemsSource=new[] { automatic }.Concat(names.Select(LabelFor)).ToArray() };
            AutomationProperties.SetName(combo,Tr(title));
            void Refresh() {
                combo.Visibility=enabled() ? Visibility.Visible : Visibility.Collapsed;
                combo.SelectedIndex=1+Array.IndexOf(names,get());
                ToolTipService.SetToolTip(combo,Hint(get()));
            }
            Refresh(); paletteUpdates.Add(Refresh);
            flag.Toggled+=(_,_)=>Refresh();
            combo.SelectionChanged+=(_,_)=>{
                int i=combo.SelectedIndex;
                if (syncing || i<0) return;
                var value=i==0 ? "" : names[i-1];
                if (get()==value) return;
                choose(value);
                ToolTipService.SetToolTip(combo,Hint(value));
                LaserPalette.Save(Value);
                redraw(false);
            };
            Children.Add(combo);
        }
        Asset("外部背景",catalog.Backgrounds,catalog.Background,()=>Value.Stage.Background,
            v=>Value.Stage=Value.Stage with { Background=v },()=>Value.Stage.Scene,v=>Value.Stage=Value.Stage with { Scene=v });
        Asset("Live2D",catalog.Models,string.Join(", ",catalog.Actors),()=>Value.Stage.Live2D,
            v=>Value.Stage=Value.Stage with { Live2D=v },()=>Value.Stage.Actor,v=>Value.Stage=Value.Stage with { Actor=v });
        Asset("NEMSYS",catalog.Decks,catalog.Themes.Any(t=>t.Has_controller) ? "game_nemsys.ifs" : catalog.Default_deck,()=>Value.Stage.Nemsys,
            v=>Value.Stage=Value.Stage with { Nemsys=v },()=>Value.Stage.Deck,v=>Value.Stage=Value.Stage with { Deck=v },true);
        var sizing=new StackPanel { Spacing=4,Visibility=Visibility.Collapsed };
        sizing.Children.Add(Label("Live2D (%)"));
        sizing.Children.Add(Number("Live2D",70,140,1,()=>Value.ActorSize,v=>Value.ActorSize=v));
        sizing.Children.Add(Label(Tr("Live2D 纵向偏移")+" (%)"));
        sizing.Children.Add(Number(Tr("Live2D 纵向偏移"),-20,20,1,()=>Value.ActorOffset,v=>Value.ActorOffset=v));
        sizing.Children.Add(Label("NEMSYS (%)"));
        sizing.Children.Add(Number("NEMSYS",80,125,1,()=>Value.DeckSize,v=>Value.DeckSize=v));
        Children.Add(Command(Tr("大小与位置")+" (%)",()=>sizing.Visibility=sizing.Visibility==Visibility.Visible ?
            Visibility.Collapsed : Visibility.Visible));
        Children.Add(sizing);
    }

    private void Reset() {
        if (data.Sdvx) LaserPalette.Save([0,1]);
        Value=new(data.Layout);
        Value.MatchStage(data.Stage);
        syncing=true;
        foreach (var update in paletteUpdates) update();
        syncing=false;
        Rebuild();
    }

    private string displayedGreen="";

    private void SubmitGreen() {
        if (green.Text!=displayedGreen && int.TryParse(green.Text,out int value)) CommitGreen(value);
        ShowGreen();
    }
    private void ShowGreen() {
        string value=Math.Clamp(Value.Readout(data,bpm),1,9999).ToString("0");
        if (green.Text!=value) green.Text=value;
        displayedGreen=value;
    }
    private void CommitGreen(double number) {
        bool switchMode=Value.Mode!=SpeedMode.FHS;
        Value.SetGreen(number,bpm);
        if (switchMode) Rebuild(false);
        else { Sync(); redraw(false); }
    }

    internal void SetLaser(int index,int choice) {
        Value.Lasers[index]=choice;
        LaserPalette.Save(Value);
        foreach (var update in paletteUpdates) update();
        redraw(false);
    }

    private StackPanel Palette(int index,string caption) {
        var title=Label(caption); title.Width=64;
        var row=Row(title);
        string[] names=[Tr("蓝色"),Tr("红色"),Tr("绿色"),Tr("黄色")];
        foreach (int i in Enumerable.Range(0,names.Length)) {
            uint rgb=LaserPalette.Colors[i];
            var fill=new SolidColorBrush(Windows.UI.Color.FromArgb(255,(byte)(rgb>>16),(byte)(rgb>>8),(byte)rgb));
            var swatch=new Grid { Width=23,Height=23,Background=fill,CornerRadius=new(12) };
            var check=new FontIcon { Glyph="\uE73E",FontSize=13,Foreground=new SolidColorBrush(Windows.UI.Color.FromArgb(255,12,16,25)) };
            swatch.Children.Add(check);
            var button=new Microsoft.UI.Xaml.Controls.Primitives.ToggleButton { Content=swatch,MinWidth=0,Width=32,Height=32,Padding=new(1) };
            AutomationProperties.SetName(button,caption+" · "+names[i]); ToolTipService.SetToolTip(button,names[i]);
            button.Click += (_,_)=>SetLaser(index,i);
            void Refresh() {
                bool active=Value.Lasers[index]==i;
                button.IsChecked=active;
                check.Visibility=active ? Visibility.Visible : Visibility.Collapsed;
            }
            Refresh(); paletteUpdates.Add(Refresh);
            row.Children.Add(button);
        }
        return row;
    }

    private void Nudge(double delta) { Value.SetSpeed(Value.Speed(data)+delta,bpm); Sync(); redraw(false); }

    private void TrackControl(string name,SdvxTrackScale scale,Func<double> get,Action<double> set) {
        Children.Add(Label(name+" (%)"));
        Children.Add(Number(name,scale.Percent(scale.Min),scale.Percent(scale.Max),.01,
            ()=>scale.Percent(get()),v=>set(scale.Stored(v)),snapTrack:true));
    }

    private StackPanel Number(string name,double min,double max,double step,Func<double> get,Action<double> set,bool snapTrack=false) {
        var label=Label(name); label.Width=86; label.Tag="data";
        var slider=new Slider { Minimum=min,Maximum=max,StepFrequency=step,Width=data.Sdvx ? 106 : 144,IsThumbToolTipEnabled=false };
        var box=new NumberBox { Minimum=min,Maximum=max,SmallChange=step,Width=104,
            SpinButtonPlacementMode=NumberBoxSpinButtonPlacementMode.Compact,NumberFormatter=new DecimalFormatter {
                IntegerDigits=1,FractionDigits=step==1 ? 0 : 2,IsGrouped=false } };
        AutomationProperties.SetName(box,name); AutomationProperties.SetName(slider,name);
        void Set(double value) {
            if (syncing || !double.IsFinite(value)) return;
            set(Math.Round(value,step==1 ? 0 : 2,MidpointRounding.AwayFromZero)); Sync(); redraw(false);
        }
        box.ValueChanged += (_,args)=>Set(args.NewValue);
        slider.ValueChanged += (_,args)=>Set(snapTrack && slider.FocusState!=FocusState.Keyboard
            ? SdvxTrackScale.Snapped(args.NewValue) : args.NewValue);
        updates.Add(()=>{
            double target=Math.Round(get(),step==1 ? 0 : 2);
            if (slider.Value!=target) slider.Value=target;
            if (box.Value!=target) box.Value=target;
        });
        return data.Sdvx ? Row(slider,box) : Row(label,slider,box);
    }
    private void Rebuild(bool lanes=true) {
        syncing=true;
        mode.SelectedIndex=(int)Value.Mode-(data.Sdvx ? 3 : 0);
        side.SelectedItem=Value.Side;
        if (speedRow.Children.Count>0) { speedRow.Children.Clear(); updates.RemoveAt(updates.Count-1); }
        speedRow.Children.Add(Value.Mode switch {
            SpeedMode.NHS=>Number("HI-SPEED",1,20,1,()=>Value.Level,v=>Value.Level=(int)v),
            SpeedMode.Lane=>Number("LANE SPEED",1,10,.01,()=>Value.Lane,v=>Value.Lane=v),
            _=>Number("HI-SPEED",Value.Mode==SpeedMode.Direct ? .5 : .01,Value.Mode==SpeedMode.Direct ? 8 : 10,.01,
                ()=>Value.Speed(data),v=>Value.SetSpeed(v,bpm))
        });
        if (lanes) BuildOrder();
        Sync(); redraw(lanes);
    }
    private void Sync() {
        syncing=true;
        foreach (var update in updates) update();
        SetTempo(bpm);
        syncing=false;
    }
    internal void SetTempo(double value) {
        bpm=value;
        live.Text=$"{bpm:0.##} BPM  ×{Value.Speed(data):0.00}";
        if (data.Sdvx || enteringGreen || green.FocusState!=FocusState.Unfocused || green.Text!=displayedGreen) return;
        ShowGreen();
    }

    private void BuildOrder() {
        order.Children.Clear();
        if (data.Layout!="dp" || Value.Side!="2P")
            order.Children.Add(Deck(data.Sdvx ? "BT" : Value.Side=="2P" ? "2P" : "1P",Value.Left));
        if (data.Layout=="dp" && Value.Side!="1P") order.Children.Add(Deck("2P",Value.Right));
    }
    private StackPanel Deck(string name,int[] keys) {
        var panel=data.Sdvx ? Row() : Row(Label(name)); panel.Spacing=data.Sdvx ? 3 : 4;
        int first=-1;
        void Changed() { BuildOrder(); redraw(true); }
        foreach (int i in Enumerable.Range(0,keys.Length)) {
            var button=new Microsoft.UI.Xaml.Controls.Primitives.ToggleButton { Content=data.Sdvx ?
                "ABCD"[keys[i]-1].ToString() : keys[i].ToString(),MinWidth=0,Width=data.Sdvx ? 25 : 26,Padding=new Thickness(1),Tag="data" };
            button.Click += (_,_)=>{
                if (first<0) { first=i; return; }
                (keys[first],keys[i])=(keys[i],keys[first]); Changed();
            };
            panel.Children.Add(button);
        }
        void Icon(Symbol symbol,string title,Action action) {
            var button=Command("",()=>{ action(); Changed(); });
            button.Content=new SymbolIcon(symbol); button.MinWidth=0; button.Width=31; button.Padding=new Thickness(2);
            AutomationProperties.SetName(button,title); ToolTipService.SetToolTip(button,title); panel.Children.Add(button);
        }
        Icon(Symbol.Switch,Tr("镜像"),()=>Array.Reverse(keys));
        Icon(Symbol.Shuffle,Tr("随机"),()=>Random.Shared.Shuffle(keys));
        Icon(Symbol.Undo,Tr("重置"),()=>Array.Sort(keys));
        return panel;
    }
}
