using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;
using Windows.Globalization.NumberFormatting;
using static IIDXResourceViewer.I18n;

namespace IIDXResourceViewer;

internal sealed record ChartTimeline(string Layout, double[][] Notes, double[][] Lasers, double[] Bars,
    double[][] Clock, double Reference, int[] Normal)
{
    public bool Sdvx => Layout=="sdvx";
    public double[] Segment(double value, int field=0) {
        int low=0, high=Clock.Length;
        while (low<high) {
            int mid=(low+high)/2;
            if (Clock[mid][field]<=value) low=mid+1;
            else high=mid;
        }
        return Clock[Math.Max(0,low-1)];
    }
    public double Beat(double time) {
        var s=Segment(time);
        return s[1]+(time-s[0])*s[3];
    }
    public double Seconds(double beat) {
        // A stop has multiple anchors on the same beat. Use the last one.
        var s=Segment(beat,1);
        return s[3]>0 ? s[0]+(beat-s[1])/s[3] : double.PositiveInfinity;
    }
}

internal enum SpeedMode { NHS, FHS, Classic, Lane, Direct }

internal sealed class ChartTuning(string layout)
{
    public SpeedMode Mode = layout=="sdvx" ? SpeedMode.Lane : SpeedMode.FHS;
    public string Side = layout=="dp" ? "DP" : "1P";
    public int Level=18;
    public double Green=300, Manual=3, Lane=6;
    public double? Anchor;
    public readonly int[] Covers=[0,0,0];
    public readonly int[] Left = layout=="sdvx" ? [1,2,3,4] : [1,2,3,4,5,6,7];
    public readonly int[] Right=[1,2,3,4,5,6,7];
    private double Visible => (1000-Covers[0]-Covers[1]-Covers[2])/1000d;
    public int Limit(int index) => 999-Covers.Sum()+Covers[index];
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

internal sealed class ChartOptions : StackPanel
{
    private readonly ChartTimeline data;
    private readonly Action<bool> redraw;
    private readonly ComboBox mode = new() { Width=144,Tag="data" };
    private readonly ComboBox side = new() { Width=84,Tag="data" };
    private readonly StackPanel speedRow = new();
    private readonly StackPanel order = new() { Spacing=6 };
    private readonly List<Action> updates=[];
    private readonly TextBlock live = Label("");
    private readonly NumberBox green = new() { Minimum=1, Maximum=9999, Width=86 };
    private bool syncing;
    private double bpm;
    internal ChartTuning Value { get; private set; }
    internal ComboBox ModeChoice => mode;
    internal ComboBox SideChoice => side;
    internal NumberBox Green => green;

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

    public ChartOptions(ChartTimeline data,ChartTuning tuning,double bpm,Action<bool> redraw) {
        this.data=data; Value=tuning; this.bpm=bpm; this.redraw=redraw;
        Width=354; Spacing=9;
        Background=new SolidColorBrush(Windows.UI.Color.FromArgb(255,31,34,43));
        var title=Label(Tr("谱面设置")); title.FontSize=16; title.Width=124;
        live.Width=146; live.Tag="data";
        Children.Add(Row(title,live,Command(Tr("重置"),()=>{ Value=new(data.Layout); Rebuild(); })));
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
            var relock=Command(Tr("重新锁定"),()=>{ Value.SetGreen(Value.Green,this.bpm); Rebuild(); });
            ToolTipService.SetToolTip(relock,Tr("按当前 BPM 恢复目标绿字"));
            Children.Add(Row(caption,green,relock));
            green.ValueChanged += (_,args)=>{
                if (!syncing && double.IsFinite(args.NewValue)) { Value.SetGreen(args.NewValue,this.bpm); Rebuild(); }
            };
            updates.Add(()=>{
                relock.IsEnabled=Value.Mode==SpeedMode.FHS;
                for (int i=2;i<controls.Children.Count;i++) ((Button)controls.Children[i]).IsEnabled=relock.IsEnabled;
            });
        }
        string[] names=["SUDDEN+","HIDDEN+","LIFT"];
        foreach (int i in Enumerable.Range(0,3)) {
            var cover=Number(names[i],0,999,1,()=>Value.Covers[i],v=>Value.SetCover(i,(int)v));
            Children.Add(cover);
        }
        Children.Add(Row(Label(Tr("轨道顺序")),Label(Tr("点两个键交换"))));
        Children.Add(order);
        mode.SelectionChanged += (_,_)=>{
            if (syncing || mode.SelectedIndex<0) return;
            Value.Mode=(SpeedMode)(mode.SelectedIndex+(data.Sdvx ? 3 : 0)); Rebuild();
        };
        side.SelectionChanged += (_,_)=>{
            if (!syncing && side.SelectedItem is string name) { Value.Side=name; BuildOrder(); redraw(true); }
        };
        Rebuild();
    }

    private void Nudge(double delta) { Value.SetSpeed(Value.Speed(data)+delta,bpm); Sync(); redraw(false); }

    private StackPanel Number(string name,double min,double max,double step,Func<double> get,Action<double> set) {
        var label=Label(name); label.Width=86; label.Tag="data";
        var slider=new Slider { Minimum=min,Maximum=max,StepFrequency=step,Width=144,IsThumbToolTipEnabled=false };
        var box=new NumberBox { Minimum=min,Maximum=max,SmallChange=step,Width=104,
            SpinButtonPlacementMode=NumberBoxSpinButtonPlacementMode.Compact,NumberFormatter=new DecimalFormatter {
                IntegerDigits=1,FractionDigits=step==1 ? 0 : 2,IsGrouped=false } };
        AutomationProperties.SetName(box,name); AutomationProperties.SetName(slider,name);
        void Set(double value) {
            if (syncing || !double.IsFinite(value)) return;
            set(Math.Round(value,step==1 ? 0 : 2,MidpointRounding.AwayFromZero)); Sync(); redraw(false);
        }
        box.ValueChanged += (_,args)=>Set(args.NewValue);
        slider.ValueChanged += (_,args)=>Set(args.NewValue);
        updates.Add(()=>{ slider.Value=box.Value=Math.Round(get(),step==1 ? 0 : 2); });
        return Row(label,slider,box);
    }
    private void Rebuild() {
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
        BuildOrder(); Sync(); redraw(true);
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
        if (data.Sdvx || green.FocusState!=FocusState.Unfocused) return;
        bool old=syncing; syncing=true;
        green.Value=Value.Readout(data,bpm);
        syncing=old;
    }

    private void BuildOrder() {
        order.Children.Clear();
        if (data.Layout!="dp" || Value.Side!="2P")
            order.Children.Add(Deck(data.Sdvx ? "BT" : Value.Side=="2P" ? "2P" : "1P",Value.Left));
        if (data.Layout=="dp" && Value.Side!="1P") order.Children.Add(Deck("2P",Value.Right));
    }
    private StackPanel Deck(string name,int[] keys) {
        var panel=Row(Label(name)); panel.Spacing=4;
        int first=-1;
        void Changed() { BuildOrder(); redraw(true); }
        foreach (int i in Enumerable.Range(0,keys.Length)) {
            var button=new Microsoft.UI.Xaml.Controls.Primitives.ToggleButton { Content=data.Sdvx ?
                "ABCD"[keys[i]-1].ToString() : keys[i].ToString(),MinWidth=0,Width=26,Padding=new Thickness(1),Tag="data" };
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
