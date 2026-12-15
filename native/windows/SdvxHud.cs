using System.Diagnostics;
using System.Globalization;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;
using Microsoft.UI.Xaml.Media.Imaging;
using static IIDXResourceViewer.I18n;

namespace IIDXResourceViewer;

internal sealed partial class SdvxStage
{
    // HUD artwork uses the selected edition's native 1080 × 1920 coordinates.
    // Scale the group once on resize; keep its layout independent of the VOX camera.
    private readonly Canvas hud=new() { IsHitTestVisible=false };
    private readonly CompositeTransform hudScale=new();
    private readonly Canvas counter=new() { IsHitTestVisible=false };
    private readonly ScaleTransform pulse=new();
    private readonly Dictionary<string,WriteableBitmap> hudImages=[];
    private readonly Dictionary<string,Image> hudParts=[];
    private readonly RectangleGeometry timeClip=new();
    private readonly TranslateTransform pointShift=new(),gaugeShift=new();
    private readonly RectangleGeometry gaugeClip=new();
    private readonly Image[] gaugeDigits=Digits();
    private readonly Image[] scoreDigits=Digits(),tailDigits=Digits(),bestDigits=Digits(),extraDigits=Digits();
    private double[]? lastScore;
    private int lastScoreMode=-1;
    private bool lastNear;
    internal string[] Rates { get; private set; }=[];
    private string lastRate="",lastFill="",lastFrame="";
    private bool lastArs;
    private int lastGauge=-1;
    private readonly Image[] bpmDigits=Digits(),laneDigits=Digits(),chainDigits=Digits();
    private static Image[] Digits() => Enumerable.Range(0,8).Select(_=>Layer()).ToArray();
    private SdvxSkin.Atlas? layout;
    private Backend? hudCore;
    private (string Chart,string Key,int Track)? hudRequest;
    private int hudToken,lastChain=-1;
    private double lastBpm=-1,lastLane=-1;
    private SdvxDisplay? lastStyle;
    private Task loadHud=Task.CompletedTask;
    internal readonly Image Transition=Layer();
    private CancellationTokenSource? transitionSource;
    private bool skipTransition;
    internal bool Transitioning => transitionSource is not null;
    internal bool Ending { get; private set; }

    private void ConfigureHud(SdvxCatalog data,SdvxTheme? next,SdvxDisplay display,Backend? core) {
        if (Transitioning && !(Ending ? display.Ending : display.Ready)) skipTransition=true;
        if (next is null || core is null) { ClearHud(); return; }
        var tag=(data.Chart,next.Key,display.Track);
        if (hudRequest==tag && hudCore==core) return;
        ClearHud();
        hudRequest=tag; hudCore=core;
        loadHud=LoadHud(data,next.Id,display.Track,core,hudToken);
    }

    private async Task LoadHud(SdvxCatalog data,int edition,int mode,Backend core,int token) {
        try {
            // Collapse fast changes to the last selected difficulty or theme.
            await Task.Delay(38);
            if (token!=hudToken) return;
            var atlas=await core.Request<SdvxSkin.Atlas>("sdvx_hud",new() {
                ["audio"]=data.Audio,["chart"]=data.Chart,["version"]=edition,["track"]=mode
            });
            if (token!=hudToken || atlas.Layout is null) return;
            var raw=await Task.Run(()=>new SdvxSkin(atlas));
            if (token!=hudToken) return;
            layout=atlas;
            hud.RenderTransform=hudScale;
            foreach (string name in atlas.Sprites.Keys)
                if (raw[name] is {} sprite) hudImages[name]=sprite.Image();
            Rates=SdvxRate.Available(hudImages.ContainsKey);
            string[] fields=["base","bed","progress","point","title","speed","jacket","gauge_back",
                ..hudImages.Keys.Where(key=>key.StartsWith("gauge_fill_",StringComparison.Ordinal)),
                ..Rates.SelectMany(id=>new[]{"gauge_"+id,"gauge_"+id+"_ars"}),
                "gauge_tag","score","score_ex","score_only_ex","chain","early","late"];
            foreach (string name in fields) {
                if (atlas.Layout.GetValueOrDefault(name) is not [double x,double y,double w,double h] ||
                    !hudImages.TryGetValue(name,out var bitmap)) continue;
                var piece=Layer();
                piece.Source=bitmap;
                if (name.StartsWith("gauge_",StringComparison.Ordinal) || name.StartsWith("score",StringComparison.Ordinal))
                    piece.Visibility=Visibility.Collapsed;
                if (name=="gauge_tag") piece.RenderTransform=gaugeShift;
                if (name=="progress") piece.Clip=timeClip;
                if (name=="point") piece.RenderTransform=pointShift;
                Place(piece,x,y,w,h);
                hudParts[name]=piece;
                hud.Children.Add(piece);
            }
            foreach (var group in new[]{bpmDigits,laneDigits,scoreDigits,tailDigits,bestDigits,extraDigits})
                foreach (var digit in group) hud.Children.Add(digit);
            foreach (var digit in gaugeDigits) {
                digit.RenderTransform=gaugeShift;
                hud.Children.Add(digit);
            }
            if (atlas.Layout.GetValueOrDefault("count") is [double mid,double top,_,double height]) {
                pulse.CenterX=mid; pulse.CenterY=top+height/2;
                counter.RenderTransform=pulse;
                foreach (var digit in chainDigits) counter.Children.Add(digit);
                hud.Children.Add(counter);
            }
            // The legacy title strip is a fallback for incomplete installations.
            if (hudParts.ContainsKey("base")) Overlay.Visibility=Visibility.Collapsed;
            changed();
            if (atlas.Warnings.Length>0) Report(string.Join("\n",atlas.Warnings.Select(w=>Tr(w))));
        } catch (Exception error) {
            if (token==hudToken) { hudRequest=null; Report(Tr(error.Message)); }
        }
    }

    private void ClearHud() {
        CancelTransition();
        hudToken++; hudCore=null; hudRequest=null; lastStyle=null;
        loadHud=Task.CompletedTask;
        layout=null; Overlay.Visibility=Visibility.Visible;
        hud.Children.Clear(); counter.Children.Clear(); hudParts.Clear(); hudImages.Clear();
        Rates=[];
        lastRate=lastFill=lastFrame=""; lastGauge=-1;
        lastScore=null; lastScoreMode=-1;
        foreach (var group in new[]{bpmDigits,laneDigits,chainDigits,gaugeDigits,scoreDigits,tailDigits,bestDigits,extraDigits})
            foreach (var digit in group) digit.Source=null;
        lastChain=-1; lastBpm=lastLane=-1;
    }

    private void ShowPart(string name,bool visible) {
        if (hudParts.TryGetValue(name,out var part)) {
            var value=visible ? Visibility.Visible : Visibility.Collapsed;
            if (part.Visibility!=value) part.Visibility=value;
        }
    }

    private void Number(Image[] digits,string field,string text,string prefix,bool centered=false,int cells=0) {
        if (layout?.Layout?.GetValueOrDefault(field) is not [double x,double y,double w,double h]) return;
        double cell=centered ? w : cells>0 ? w/cells : (layout.Version==5 && field!="gauge_number" ? .875 : .64)*h;
        double total=text.Length*cell-(text.Contains('.') ? cell-.30*h : 0);
        double left=centered ? x-total/2 : x+w-total;
        for (int i=0;i<digits.Length;i++) {
            var view=digits[i];
            if (i>=text.Length) { view.Source=null; continue; }
            bool point=text[i]=='.';
            double width=point ? .3*h : cell;
            var glyph=hudImages.GetValueOrDefault(point ? "speed_dot" : prefix+text[i]);
            if (glyph is null && prefix=="alt_") glyph=hudImages.GetValueOrDefault("digit_"+text[i]);
            if (glyph is null && (prefix=="gauge_num_" || cells>0)) glyph=hudImages.GetValueOrDefault("speed_"+text[i]);
            view.Source=glyph;
            Place(view,left,y,width,h);
            left+=width;
        }
    }

    private void DrawScore(int mode,double[]? frame) {
        if (lastScoreMode==mode && lastScore==frame) return;
        lastScoreMode=mode; lastScore=frame;
        string board=mode switch { 1=>"score",2=>"score_only_ex",3=>"score_ex",_=>"" };
        if (board!="" && !hudParts.ContainsKey(board)) board="score";
        ShowPart("score",board=="score");
        ShowPart("score_only_ex",board=="score_only_ex");
        ShowPart("score_ex",board=="score_ex");
        bool shown=board!="" && hudParts.ContainsKey(board);
        int score=(int)(frame?[3] ?? 0),ex=(int)(frame?[4] ?? 0),maximum=(int)(frame?[7] ?? 0);
        string digits=!shown ? "" : mode==2 ? ex.ToString("D5",CultureInfo.InvariantCulture) :
            score.ToString("D8",CultureInfo.InvariantCulture);
        bool split=mode!=2 && layout?.Layout is {} boxes && boxes.ContainsKey("score_head") && boxes.ContainsKey("score_tail");
        Number(scoreDigits,split ? "score_head" : "score_number",split && shown ? digits[..4] : digits,
            "score_",cells:split ? 4 : 8);
        Number(tailDigits,"score_tail",split && shown ? digits[4..] : "","score_tail_",cells:4);
        Number(bestDigits,"score_chain",shown ? maximum.ToString(CultureInfo.InvariantCulture) : "","score_small_",cells:4);
        Number(extraDigits,"score_extra",board=="score_ex" ? ex.ToString(CultureInfo.InvariantCulture) : "","score_small_",cells:5);
    }

    private void DrawRate(ChartTuning tuning,int hits,int total,double[]? frame) {
        if (Rates.Length==0 || layout?.Layout is null) return;
        var style=tuning.Display;
        string name=SdvxRate.Resolve(style.Gauge,Rates);
        if (style.AutoGauge && name!="" && frame?[6]==1) name="effective";
        bool ars=style.Ars && SdvxRate.SupportsArs(name);
        int value=name=="" ? 0 : !style.AutoGauge ? tuning.GaugeValue :
            frame is null ? SdvxRate.Automatic(name,hits,total) : Math.Clamp((int)frame[5],0,100);
        if (value==lastGauge && lastRate==name && lastArs==ars) return;
        lastGauge=value; lastArs=ars; lastRate=name;
        ShowPart("gauge_back",name!="");
        ShowPart("gauge_tag",name!="");
        Number(gaugeDigits,"gauge_number",name=="" ? "" : value.ToString(CultureInfo.InvariantCulture),"gauge_num_");
        if (name=="") { ShowPart(lastFill,false); ShowPart(lastFrame,false); return; }
        // On the original HUD the percentage tab moves with the top of the bar.
        double remaining=1-value/100d;
        double travel=layout.Layout.GetValueOrDefault("gauge_travel") is [_,_,_,double distance]
            ? distance : layout.Version==5 ? 496 : 500;
        gaugeShift.Y=remaining*travel;
        string oldFrame=lastFrame,oldFill=lastFill;
        lastFrame="gauge_"+name;
        lastFill="gauge_fill_"+name;
        if (ars && hudParts.ContainsKey(lastFrame+"_ars")) lastFrame+="_ars";
        if (ars && hudParts.ContainsKey(lastFill+"_ars")) lastFill+="_ars";
        if (name=="effective" && value>=70 && hudParts.ContainsKey("gauge_fill_clear")) lastFill="gauge_fill_clear";
        if (oldFrame!=lastFrame) ShowPart(oldFrame,false);
        if (oldFill!=lastFill) ShowPart(oldFill,false);
        if (hudParts.TryGetValue(lastFill,out var fill)) {
            if (fill.Clip!=gaugeClip) fill.Clip=gaugeClip;
            gaugeClip.Rect=new(0,fill.Height*remaining,fill.Width,fill.Height*value/100d);
            ShowPart(lastFill,value>0);
        }
        ShowPart(lastFrame,true);
    }

    internal void DrawHud(ChartTimeline data,double time,double duration,ChartTuning tuning,
                          double bpm,double scroll,ChartVisuals visual) {
        var style=tuning.Display;
        if (layout?.Layout is null) return;
        double shift=visual.Hud*1920*unit;
        if (hudScale.TranslateY!=shift) hudScale.TranslateY=shift;
        DrawProfile(tuning,time);
        if (lastStyle!=style) {
            foreach (string name in new[]{"bed","progress","point","title"}) ShowPart(name,style.ShowInfo);
            ShowPart("jacket",style.ShowJacket);
            ShowPart("speed",style.ShowSpeed);
            foreach (var image in bpmDigits.Concat(laneDigits))
                image.Visibility=style.ShowSpeed ? Visibility.Visible : Visibility.Collapsed;
            lastStyle=style;
            lastChain=-1;
        }
        if (style.ShowInfo && layout.Layout.GetValueOrDefault("progress") is [_,_,double width,double height]) {
            double distance=duration>0 ? width*Math.Clamp(time/duration,0,1) : 0;
            timeClip.Rect=new(0,0,distance,height);
            pointShift.X=distance;
        }
        if (style.ShowSpeed) {
            double lane=Math.Round(tuning.Readout(data,scroll),2);
            if (lastBpm!=bpm) {
                lastBpm=bpm;
                Number(bpmDigits,"bpm",bpm.ToString("0",CultureInfo.InvariantCulture),"speed_");
            }
            if (lastLane!=lane) {
                lastLane=lane;
                Number(laneDigits,"lane",lane.ToString("0.00",CultureInfo.InvariantCulture),"speed_");
            }
        }
        var times=data.Chain;
        var frame=run?.At(time);
        int hits=frame is null && times is { Length:>0 } ? ChartTrack.LowerBound(times,Math.BitIncrement(time)) : 0;
        DrawScore(style.Score,frame);
        DrawRate(tuning,hits,times?.Length ?? 0,frame);
        int count=style.Combo ? (int)(frame?[2] ?? hits) : 0;
        bool isNear=frame is null ? style.Judgment==0 : frame[1]==2;
        if (lastChain!=count || lastNear!=isNear) {
            lastChain=count; lastNear=isNear;
            ShowPart("chain",count>0);
            Number(chainDigits,"count",count>0 ? count.ToString(CultureInfo.InvariantCulture) : "",
                isNear ? "alt_" : "digit_",true);
        }
        double elapsed=count>0 ? time-(frame?[0] ?? times![hits-1]) : double.PositiveInfinity;
        double scale=1+.06*Math.Max(0,1-elapsed/.085);
        if (pulse.ScaleX!=scale) pulse.ScaleX=pulse.ScaleY=scale;
        bool near=isNear && elapsed<.24;
        ShowPart("early",near && !style.Late);
        ShowPart("late",near && style.Late);
        if (near && hudParts.TryGetValue(style.Late ? "late" : "early",out var timing))
            timing.Opacity=Math.Min(1,(.24-elapsed)*10);
    }

    internal void CancelTransition() {
        transitionSource?.Cancel();
        transitionSource=null;
        Ending=false;
        Transition.Source=null;
    }

    // Play both bookends against a wall clock. The player stays at the first
    // or final audio sample until the clip finishes. Seeking invalidates it.
    internal async Task<bool> ShowTransition(ChartTimeline? chart=null,ChartTuning? tuning=null,double finalTime=0) {
        if (hudCore is not {} core || catalog is not {} data || theme is not {} edition) return true;
        CancelTransition();
        using var active=new CancellationTokenSource();
        transitionSource=active;
        skipTransition=false;
        Ending=chart is not null;
        try {
            var token=active.Token;
            await loadHud.WaitAsync(token);
            token.ThrowIfCancellationRequested();
            if (layout is null) return true;
            double duration=layout.Ready_seconds;
            string method="sdvx_ready_frame";
            var args=new Dictionary<string,object> { ["audio"]=data.Audio,["version"]=edition.Id };
            if (chart is not null && tuning is not null) {
                await loadRun.WaitAsync(token);
                token.ThrowIfCancellationRequested();
                var style=tuning.Display;
                string name=SdvxRate.Resolve(style.Gauge,Rates);
                if (name=="") {
                    name="effective";
                    style=style with { AutoGauge=true };
                }
                var chain=chart.Chain ?? [];
                int hits=ChartTrack.LowerBound(chain,Math.BitIncrement(finalTime));
                int value=style.AutoGauge ? SdvxRate.Automatic(name,hits,chain.Length) : tuning.GaugeValue;
                string result=style.AutoGauge && run is not null ? run.Result : SdvxRate.Result(style,name,value,layout.End_durations);
                if (result=="perfect_s" && layout.End_durations?.ContainsKey(result)!=true) result="perfect";
                if (result!="crash" && layout.End_durations?.ContainsKey(result)!=true) result="complete";
                duration=layout.End_durations?.GetValueOrDefault(result,layout.End_seconds) ?? layout.End_seconds;
                method="sdvx_end_frame";
                args["result"]=result;
                changed();
            }
            if (duration<=0 || duration>30) return true;
            using var reader=new RawFrameReader();
            var clock=new Stopwatch();
            while (!skipTransition && clock.Elapsed.TotalSeconds<duration) {
                double time=clock.Elapsed.TotalSeconds;
                args["seconds"]=time;
                var frame=await core.Request<PreviewReply>(method,args);
                token.ThrowIfCancellationRequested();
                if (frame.Kind=="raw") {
                    var image=reader.Read(frame);
                    if (Transition.Source!=image) Transition.Source=image;
                } else if (frame.Kind!="unchanged") break;
                if (!clock.IsRunning) clock.Start();
                double wait=(Math.Floor(time*60)+1)/60-clock.Elapsed.TotalSeconds;
                if (wait>0) await Task.Delay(TimeSpan.FromSeconds(wait),token);
            }
        } catch (OperationCanceledException) { return false; }
          catch (Exception error) { if (!active.IsCancellationRequested) Report(Tr(error.Message)); }
        finally {
            if (active==transitionSource) { transitionSource=null; Transition.Source=null; Ending=false; }
        }
        return !active.IsCancellationRequested;
    }
}
