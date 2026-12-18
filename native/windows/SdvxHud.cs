using System.Diagnostics;
using Windows.Media.Core;
using Windows.Media.Playback;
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
    private readonly TranslateTransform pointShift=new(),gaugeShift=new(),songShift=new();
    private Canvas? songWindow;
    private double songSpeed,songHold,songTravel;
    private readonly Image[] gaugeDigits=Digits();
    private readonly Image[] scoreDigits=Digits(),tailDigits=Digits(),bestDigits=Digits(),extraDigits=Digits(),deltaDigits=Digits();
    private double[]? lastScore;
    private int lastScoreMode=-1;
    private bool lastBroken;
    internal string[] Rates { get; private set; }=[];
    private string lastRate="",lastFill="",lastFrame="";
    private bool lastArs;
    private double lastGauge=-1;
    private int lastRank;
    private readonly Image[] msDigits=Digits(),nextTempo=Digits(),nextSpeed=Digits();
    private readonly Image earlyLate=Layer(),earlyGlow=Layer();
    private double[]? earlyCurve;
    private (double[]? Hit,int Mode,int Timing,int Offset,bool Swap,bool Late) lastTiming;
    private (double[]? Change,double Speed) preview;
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
    private TransitionClock? transitionClock;
    internal bool Transitioning => transitionSource is not null;
    internal bool Ending { get; private set; }

    private void ConfigureHud(SdvxCatalog data,SdvxTheme? next,SdvxDisplay display,Backend? core) {
        if (Transitioning && !(Ending ? display.Ending : display.Ready)) {
            if (TransitionPaused) CancelTransition();
            else skipTransition=true;
        }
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
                "gauge_tag","score_ex","score_only_ex","max_panel","max_both","chain","rank_1","rank_2","rank_3","rank_4","rank_5"];
            foreach (string name in fields) {
                if (atlas.Layout.GetValueOrDefault(name) is not [double x,double y,double w,double h] ||
                    !hudImages.TryGetValue(name,out var bitmap)) continue;
                var piece=Layer();
                piece.Source=bitmap;
                if (name.StartsWith("rank_",StringComparison.Ordinal) || name is "max_panel" or "max_both" || name.StartsWith("gauge_",StringComparison.Ordinal) || name.StartsWith("score",StringComparison.Ordinal))
                    piece.Visibility=Visibility.Collapsed;
                if (name=="gauge_tag") piece.RenderTransform=gaugeShift;
                // Each WinUI clip has one owner, even when its fill is hidden at the clear threshold.
                if (name=="progress" || name.StartsWith("gauge_fill_",StringComparison.Ordinal))
                    piece.Clip=new RectangleGeometry();
                if (name=="point") piece.RenderTransform=pointShift;
                Place(piece,x,y,w,h);
                hudParts[name]=piece;
                hud.Children.Add(piece);
            }
            if (atlas.Layout.GetValueOrDefault("song_window") is [double sx,double sy,double sw,double sh] &&
                atlas.Layout.GetValueOrDefault("song_scroll") is [double speed,double hold,double gap] &&
                hudImages.TryGetValue("song_text",out var label)) {
                songSpeed=speed; songHold=hold; songTravel=label.PixelWidth+gap;
                songWindow=new Canvas { Clip=new RectangleGeometry { Rect=new(0,0,sw,sh) } };
                Place(songWindow,sx,sy,sw,sh);
                var strip=new Canvas { RenderTransform=songShift };
                foreach (var x in new[]{0d,songTravel}) {
                    var line=Layer();
                    line.Source=label;
                    Place(line,x,0,label.PixelWidth,label.PixelHeight);
                    strip.Children.Add(line);
                }
                songWindow.Children.Add(strip);
                hud.Children.Add(songWindow);
            }
            hud.Children.Add(earlyLate);
            hud.Children.Add(earlyGlow);
            foreach (var group in new[]{msDigits,nextTempo,nextSpeed,bpmDigits,laneDigits,scoreDigits,tailDigits,bestDigits,extraDigits,deltaDigits})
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
        prepared=null;
        hudToken++; hudCore=null; hudRequest=null; lastStyle=null;
        loadHud=Task.CompletedTask;
        layout=null; songWindow=null; Overlay.Visibility=Visibility.Visible;
        hud.Children.Clear(); counter.Children.Clear(); hudParts.Clear(); hudImages.Clear();
        Rates=[];
        lastRate=lastFill=lastFrame=""; lastGauge=-1;
        lastScore=null; lastScoreMode=-1;
        lastTiming=default; preview=default; earlyLate.Source=earlyGlow.Source=null; earlyCurve=null;
        lastBpm=lastLane=-1;
        foreach (var group in new[]{msDigits,nextTempo,nextSpeed,bpmDigits,laneDigits,chainDigits,gaugeDigits,scoreDigits,tailDigits,bestDigits,extraDigits,deltaDigits})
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
        if (field=="gauge_number" && layout.Layout.GetValueOrDefault("gauge_cells") is [_,double dot,double fraction]) {
            double unit=w/(2+dot+fraction),right=x+w;
            int pointIndex=text.IndexOf('.');
            for (int i=digits.Length-1;i>=0;i--) {
                var view=digits[i];
                if (i>=text.Length) { view.Source=null; continue; }
                bool small=pointIndex>=0 && i>pointIndex;
                double width=unit*(i==pointIndex ? dot : small ? fraction : 1);
                right-=width;
                string key=i==pointIndex ? "gauge_num_dot" : (small ? "gauge_frac_" : prefix)+text[i];
                view.Source=hudImages.GetValueOrDefault(key);
                Place(view,right,y,width,h);
            }
            return;
        }
        double cell=centered ? w : cells>0 ? w/cells : (layout.Version==5 && field!="gauge_number" ? .875 :
            layout.Version>=6 && field!="gauge_number" ? .70 : .64)*h;
        bool delta=prefix=="delta_" && text.Length>0;
        if (delta) cell=Math.Min(h*.95,w/text.Length);
        double total=text.Length*cell-(text.Contains('.') ? cell-.30*h : 0);
        double left=centered ? x-total/2 : delta ? x+(w-total)/2 : x+w-total;
        for (int i=0;i<digits.Length;i++) {
            var view=digits[i];
            if (i>=text.Length) { view.Source=null; continue; }
            bool point=text[i]=='.';
            double width=point ? .3*h : cell;
            var glyph=hudImages.GetValueOrDefault(point ? "speed_dot" : prefix+text[i]);
            if (glyph is null && prefix=="alt_") glyph=hudImages.GetValueOrDefault("digit_"+text[i]);
            if (glyph is null && (prefix=="gauge_num_" || cells>0)) glyph=hudImages.GetValueOrDefault("speed_"+text[i]);
            if (centered) view.Opacity=i<text.Length-1 && text.AsSpan(0,i+1).IndexOfAnyExcept('0')<0 ? .29 : 1;
            view.Source=glyph;
            Place(view,left,y,width,h);
            left+=width;
        }
    }

    private void DrawScore(int mode,double[]? frame) {
        if (lastScoreMode==mode && lastScore==frame) return;
        lastScoreMode=mode; lastScore=frame;
        string board=mode switch { 0=>"",2=>"score_only_ex",_=>"score_ex" };
        bool withMax=mode==2 && hudParts.ContainsKey("max_panel");
        bool combined=mode==3 && hudParts.ContainsKey("max_both");
        ShowPart("max_panel",withMax);
        ShowPart("max_both",combined);
        ShowPart("score_only_ex",board=="score_only_ex");
        ShowPart("score_ex",board=="score_ex");
        bool shown=board!="" && hudParts.ContainsKey(board);
        int score=(int)(frame?[3] ?? 0),ex=(int)(frame?[4] ?? 0),maximum=(int)(frame?[7] ?? 0);
        string digits=!shown ? "" : mode==2 ? ex.ToString("D5",CultureInfo.InvariantCulture) :
            score.ToString("D8",CultureInfo.InvariantCulture);
        bool split=mode!=2 && layout?.Layout is {} boxes && boxes.ContainsKey("score_head") && boxes.ContainsKey("score_tail");
        Number(scoreDigits,split ? "score_head" : withMax ? "ex_number" : "score_number",
            split && shown ? digits[..4] : digits,withMax ? "ex_main_" : "score_",cells:split ? 4 : withMax ? 5 : 8);
        int lost=frame is {Length:>9} ? (int)frame[9] : 0;
        Number(deltaDigits,combined ? "both_delta" : "max_delta",withMax || combined ? "-"+lost.ToString(CultureInfo.InvariantCulture) : "","delta_",cells:6);
        Number(tailDigits,"score_tail",split && shown ? digits[4..] : "","score_tail_",cells:4);
        Number(bestDigits,"score_chain",shown ? maximum.ToString(layout?.Version>=5 ? "D4" : "D",CultureInfo.InvariantCulture) : "","score_small_",cells:4);
        Number(extraDigits,"score_extra",board=="score_ex" ? ex.ToString(CultureInfo.InvariantCulture) : "",
            hudImages.ContainsKey("ex_small_0") ? "ex_small_" : "score_small_",cells:5);
    }

    private void DrawRate(ChartTuning tuning,int hits,int total,double time,double[]? frame) {
        if (Rates.Length==0 || layout?.Layout is null) return;
        var style=tuning.Display;
        string name=SdvxRate.Resolve(style.Gauge,Rates);
        string initialGauge=name;
        bool ars=style.Ars && SdvxRate.SupportsArs(name);
        if (ars && style.AutoGauge && frame is {} switched) {
            int stage=(int)switched[6];
            if (initialGauge=="maxxive") name=stage>=2 ? "effective" : stage==1 ? "excessive" : initialGauge;
            else if (initialGauge=="excessive" && stage>=1) name="effective";
        }
        double value=name=="" ? 0 : !style.AutoGauge ? tuning.GaugeValue :
            frame is null ? SdvxRate.Automatic(name,hits,total) :
            Math.Clamp(run?.Gauge(time,initialGauge=="effective" ? 0 : 100) ?? frame[5],0,100);
        int rank=name=="variative" ? style.Rank : 0;
        if (value==lastGauge && lastRate==name && lastArs==ars && rank==lastRank) return;
        for (int i=1;i<=5;i++) ShowPart("rank_"+i,i<=rank);
        lastRank=rank;
        lastGauge=value; lastArs=ars; lastRate=name;
        ShowPart("gauge_back",name!="");
        ShowPart("gauge_tag",name!="");
        string gaugeText=name=="" ? "" : SdvxRate.Percentage(value,layout.Version);
        Number(gaugeDigits,"gauge_number",gaugeText,"gauge_num_");
        if (name=="") { ShowPart(lastFill,false); ShowPart(lastFrame,false); return; }
        // On the original HUD the percentage tab moves with the top of the bar.
        double remaining=1-value/100d;
        double travel=layout.Layout.GetValueOrDefault("gauge_travel") is [_,_,_,double distance]
            ? distance : layout.Version==5 ? 496 : 500;
        gaugeShift.Y=remaining*travel;
        string oldFrame=lastFrame,oldFill=lastFill;
        lastFrame="gauge_"+name;
        lastFill="gauge_fill_"+name;
        if (ars && name!="effective" && hudParts.ContainsKey(lastFrame+"_ars")) lastFrame+="_ars";
        if (ars && name!="effective" && hudParts.ContainsKey(lastFill+"_ars")) lastFill+="_ars";
        if (name=="effective" && value>=70 && hudParts.ContainsKey("gauge_fill_clear")) lastFill="gauge_fill_clear";
        if (oldFrame!=lastFrame) ShowPart(oldFrame,false);
        if (oldFill!=lastFill) ShowPart(oldFill,false);
        if (hudParts.TryGetValue(lastFill,out var fill)) {
            fill.Clip.Rect=new(0,fill.Height*remaining,fill.Width,fill.Height*value/100d);
            ShowPart(lastFill,value>0);
        }
        ShowPart(lastFrame,true);
    }

    private void CueDigits(Image[] digits,string field,string text,string color,double yOffset=0) {
        if (layout?.Layout?.GetValueOrDefault(field) is not [double x,double y,double w,double h]) return;
        y+=yOffset;
        double right=x+w,advance=digits==msDigits ? w/4.5 : h;
        for (int i=0;i<digits.Length;i++) {
            var view=digits[i];
            if (i>=text.Length) { view.Source=null; continue; }
            char c=text[^(i+1)];
            double width=advance*(c=='.' ? .29 : c=='m' ? .86 : .67);
            right-=width;
            view.Source=hudImages.GetValueOrDefault("cue_"+color+"_"+c);
            Place(view,right,y,width,h);
        }
    }

    private void ShowTiming(SdvxDisplay style,double time) {
        int threshold=style.Timing*style.Milliseconds==0 ? Math.Max(style.Timing,style.Milliseconds) : Math.Min(style.Timing,style.Milliseconds);
        var sample=layout?.Layout?.GetValueOrDefault("early_pulse");
        double duration=sample is { Length:>=4 } ? ((sample.Length-1)/3)/sample[0] : 1;
        var hit=style.ShowJudgment && style.JudgmentPosition>1 ? run?.Feedback(time,threshold,duration) : null;
        var state=(hit,style.Judgment,style.Timing,style.Milliseconds,style.InvertTiming,style.Late);
        double yOffset=style.JudgmentPosition switch { 2=>228,3=>-1,4=>-264,5=>-489,_=>0 };
        if (state!=lastTiming) {
            lastTiming=state;
            earlyLate.Source=earlyGlow.Source=null; earlyCurve=null;
            int grade=(int)(hit?[1] ?? -1);
            bool early=style.Judgment==0 ? !style.Late : hit?[2]<0;
            string label=early ? "early" : "late",color=early!=style.InvertTiming ? "red" : "blue";
            bool word=style.Timing>0 && grade>=style.Timing;
            bool offset=style.Milliseconds>0 && grade>=style.Milliseconds;
            if (word && layout?.Layout?.GetValueOrDefault(offset ? label+"_pair" : label)
                is [double x,double y,double w,double h]) {
                earlyLate.Source=hudImages.GetValueOrDefault(label+"_"+color);
                Place(earlyLate,x,y+yOffset,w,h);
                earlyCurve=layout.Layout.GetValueOrDefault(label+"_pulse");
                if (earlyCurve is { Length:>=4 }) earlyGlow.Source=earlyLate.Source;
            }
            string ms=offset ?
                (early ? "-" : "+")+(Math.Abs(hit![2])/10).ToString("0.0",CultureInfo.InvariantCulture)+"ms" : "";
            CueDigits(msDigits,word ? "timing_ms_pair" : "timing_ms",ms,color,yOffset);
        }
        if (hit is null) return;
        double age=time-hit[0],alpha=Math.Clamp((duration-age)*10,0,1);
        if (earlyCurve is { Length:>=4 } curve) {
            int f=Math.Min(curve.Length-3,1+3*(int)(age*curve[0]));
            double scale=curve[f+2],w=earlyLate.Width,h=earlyLate.Height;
            earlyLate.Opacity=curve[f]; earlyGlow.Opacity=curve[f+1];
            Place(earlyGlow,Canvas.GetLeft(earlyLate)+w*(1-scale)/2,Canvas.GetTop(earlyLate)+h*(1-scale)/2,w*scale,h*scale);
        } else if (earlyLate.Opacity!=alpha) earlyLate.Opacity=alpha;
        if (msDigits[0].Opacity!=alpha) foreach (var digit in msDigits) digit.Opacity=alpha;
    }

    internal void DrawHud(ChartTimeline data,double time,double duration,ChartTuning tuning,
                          double bpm,double scroll,ChartVisuals visual) {
        var style=tuning.Display;
        if (!Offline && !Transitioning && layout is not null && theme?.Id>=5) {
            double boundary=data.Play_end>0 ? data.Play_end : duration;
            if (style.Ending && time>0.5 && time<boundary && boundary-time<8)
                PrepareTransition(EndingResult(data,tuning,boundary));
            else if (style.Ready && time==0) PrepareTransition(null);
        }
        var visibility=style.ShowHud ? Visibility.Visible : Visibility.Collapsed;
        if (hud.Visibility!=visibility) hud.Visibility=profileLayer.Visibility=visibility;
        var fallback=style.ShowHud && !hudParts.ContainsKey("base") ? Visibility.Visible : Visibility.Collapsed;
        if (Overlay.Visibility!=fallback) Overlay.Visibility=fallback;
        if (layout?.Layout is null || !style.ShowHud) return;
        double shift=visual.Hud*1920*unit;
        if (hudScale.TranslateY!=shift) hudScale.TranslateY=shift;
        DrawProfile(tuning,time);
        if (lastStyle!=style) {
            foreach (string name in new[]{"bed","progress","point","title"}) ShowPart(name,style.ShowInfo);
            if (songWindow!=null) songWindow.Visibility=style.ShowInfo ? Visibility.Visible : Visibility.Collapsed;
            ShowPart("jacket",style.ShowJacket);
            ShowPart("speed",style.ShowSpeed);
            foreach (var image in bpmDigits.Concat(laneDigits))
                image.Visibility=style.ShowSpeed ? Visibility.Visible : Visibility.Collapsed;
            lastStyle=style;
            lastChain=-1;
        }
        if (style.ShowInfo && layout.Layout.GetValueOrDefault("progress") is [_,_,double width,double height]) {
            double distance=duration>0 ? width*Math.Clamp(time/duration,0,1) : 0;
            if (hudParts.TryGetValue("progress",out var bar)) bar.Clip.Rect=new(0,0,distance,height);
            pointShift.X=distance;
            if (songWindow!=null) {
                double titleTime=time%(songHold+songTravel/songSpeed);
                songShift.X=-Math.Max(0,titleTime-songHold)*songSpeed;
            }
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
        var upcoming=style.ShowSpeed && style.NextBpm ? data.UpcomingBpm(time) : null;
        double predicted=upcoming is null ? 0 : tuning.Readout(data,upcoming[3]*60);
        if (preview!=(upcoming,predicted)) {
            preview=(upcoming,predicted);
            string color=upcoming?[2]>bpm ? "red" : "blue";
            CueDigits(nextTempo,"next_bpm",upcoming is null ? "" : upcoming[2].ToString("0",CultureInfo.InvariantCulture),color);
            CueDigits(nextSpeed,"next_lane",upcoming is null ? "" : predicted.ToString("0.00",CultureInfo.InvariantCulture),color);
        }
        var times=data.Chain;
        var frame=run?.At(time);
        int hits=frame is null && times is { Length:>0 } ? ChartTrack.LowerBound(times,Math.BitIncrement(time)) : 0;
        DrawScore(style.Score,frame);
        DrawRate(tuning,hits,times?.Length ?? 0,time,frame);
        int count=style.Combo ? (int)(frame?[2] ?? hits) : 0;
        bool broken=frame is { Length:>10 } && frame[10]!=0;
        if (lastChain!=count || lastBroken!=broken) {
            lastChain=count; lastBroken=broken;
            bool modern=layout.Version>=6;
            bool padded=layout.Version>=5;
            bool visible=style.Combo && (padded || count>0);
            ShowPart("chain",visible);
            if (hudParts.TryGetValue("chain",out var title)) title.Opacity=modern ? .7 : 1;
            Number(chainDigits,"count",visible ? count.ToString(padded ? "D4" : "D",CultureInfo.InvariantCulture) : "",
                broken ? "alt_" : "digit_",true);
        }
        double elapsed=count>0 ? time-(frame?[0] ?? times![hits-1]) : double.PositiveInfinity;
        double scale=1+.06*Math.Max(0,1-elapsed/.085);
        if (pulse.ScaleX!=scale) pulse.ScaleX=pulse.ScaleY=scale;
        ShowTiming(style,wanted);
    }

    private (string? Result,int Crew)? prepared;
    private int ActiveCrew => Math.Max(0,ProfileAtlas?.Crew ?? 0);
    private double clipDuration;
    internal double IntroRemaining => !Ending && transitionClock is {} clock ? Math.Max(0,clipDuration-clock.Seconds) : 0;

    private string EndingResult(ChartTimeline chart,ChartTuning tuning,double finalTime) {
        var style=tuning.Display;
        string name=SdvxRate.Resolve(style.Gauge,Rates);
        if (name=="") { name="effective"; style=style with { AutoGauge=true }; }
        var chain=chart.Chain ?? [];
        int hits=ChartTrack.LowerBound(chain,Math.BitIncrement(finalTime));
        int value=style.AutoGauge ? SdvxRate.Automatic(name,hits,chain.Length) : tuning.GaugeValue;
        string result=SdvxRate.Result(style,name,value,layout?.End_durations);
        if (run is not null && (style.AutoGauge || (result!="crash" && run.Result!="crash"))) result=run.Result;
        return result;
    }

    private async void PrepareTransition(string? result) {
        if (hudCore is not {} core || catalog is not {} data || theme is not {} edition) return;
        int crew=result is null ? 0 : ActiveCrew;
        if (prepared is {} key && key==(result,crew)) return;
        prepared=(result,crew);
        var args=new Dictionary<string,object> {
            ["audio"]=data.Audio,["version"]=edition.Id,["prepare"]=true,["crew"]=crew
        };
        if (result is not null) args["result"]=result;
        try { await core.Request<PreviewReply>(result is null ? "sdvx_ready_frame" : "sdvx_end_frame",args); }
        catch (Exception) { /* Optional warm-up. Playback reports persistent errors. */ }
    }

    private sealed class TransitionClock : IDisposable {
        private readonly Stopwatch clock=new();
        private MediaPlayer? cue;
        private MediaSource? sound;
        private TaskCompletionSource? resume;
        private bool started;
        private double correction, previous;
        internal double Seconds {
            get {
                // Keep the playhead continuous between audio buffers, and after
                // the cue drains. Only correct sustained drift, never rewind.
                double time=clock.Elapsed.TotalSeconds+correction;
                if (clock.IsRunning && cue?.PlaybackSession is { PlaybackState:Windows.Media.Playback.MediaPlaybackState.Playing } session) {
                    double drift=session.Position.TotalSeconds-time;
                    if (Math.Abs(drift) is >.025 and <.25) {
                        double adjust=Math.Clamp(drift*.1,-.002,.002);
                        correction+=adjust;
                        time+=adjust;
                    }
                }
                return previous=Math.Max(previous,time);
            }
        }
        internal bool Paused => resume is not null;

        internal async Task Start(string? path,MediaPlayer player,CancellationToken token) {
            if (!string.IsNullOrEmpty(path)) {
                try {
                    var opened=new TaskCompletionSource<bool>(TaskCreationOptions.RunContinuationsAsynchronously);
                    cue=new() { AutoPlay=false, IsMuted=player.IsMuted, Volume=player.Volume, CommandManager={ IsEnabled=false } };
                    cue.MediaOpened+=(_,_)=>opened.TrySetResult(true);
                    cue.MediaFailed+=(_,_)=>opened.TrySetResult(false);
                    sound=MediaSource.CreateFromUri(new Uri(path));
                    cue.Source=sound;
                    if (!await opened.Task.WaitAsync(TimeSpan.FromSeconds(2),token)) CloseSound();
                } catch (OperationCanceledException) { throw; }
                  catch (Exception) { CloseSound(); } // A missing sound device must not block the picture.
            }
            token.ThrowIfCancellationRequested();
            started=true;
            if (!Paused) Run();
        }

        private void Run() {
            clock.Start();
            if (cue is not null && Seconds<cue.PlaybackSession.NaturalDuration.TotalSeconds) {
                if (Seconds>0.02) cue.PlaybackSession.Position=TimeSpan.FromSeconds(Seconds);
                cue.Play();
            }
        }

        internal void Pause(bool pause) {
            if (pause==Paused) return;
            if (pause) {
                resume=new(TaskCreationOptions.RunContinuationsAsynchronously);
                clock.Stop();
                if (started) cue?.Pause();
            } else {
                if (started) Run();
                resume?.TrySetResult();
                resume=null;
            }
        }

        internal Task Wait(CancellationToken token) => resume?.Task.WaitAsync(token) ?? Task.CompletedTask;

        private void CloseSound() {
            cue?.Dispose(); cue=null;
            sound?.Dispose(); sound=null;
        }
        public void Dispose() { clock.Stop(); CloseSound(); }
    }

    internal double TransitionTime => transitionClock?.Seconds ?? 0;
    internal bool TransitionPaused => transitionClock?.Paused==true;
    internal void PauseTransition(bool pause) {
        transitionClock?.Pause(pause);
        redrawIntro();
    }

    internal void CancelTransition() {
        transitionClock?.Dispose();
        transitionClock=null;
        transitionSource?.Cancel();
        transitionSource=null;
        Ending=false;
        Transition.Source=null;
    }

    // READY precedes the song. The result has its own clock so it can
    // overlap the final audio fade and continue after MediaEnded.
    internal async Task<bool> ShowTransition(MediaPlayer player,ChartTimeline? chart=null,ChartTuning? tuning=null,double finalTime=0) {
        if (hudCore is not {} core || catalog is not {} data || theme is not {} edition) return true;
        CancelTransition();
        using var active=new CancellationTokenSource();
        using var clock=new TransitionClock();
        transitionClock=clock;
        transitionSource=active;
        skipTransition=false;
        clipDuration=0;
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
                string result=EndingResult(chart,tuning,finalTime);
                args["crew"]=ActiveCrew;
                duration=layout.End_durations?.GetValueOrDefault(result,layout.End_seconds) ?? layout.End_seconds;
                method="sdvx_end_frame";
                args["result"]=result;
                changed();
            }
            if (duration<=0 || duration>30) return true;
            using var reader=new RawFrameReader();
            bool first=true;
            double fps=60,latency=0,pictureEnd=double.PositiveInfinity;
            while (!skipTransition && clock.Seconds<duration) {
                if (!first) await clock.Wait(token);
                token.ThrowIfCancellationRequested();
                double elapsed=clock.Seconds;
                if (elapsed>=pictureEnd) {
                    // Keep scrolling at compositor cadence without polling the
                    // backend for the last, already transparent, READY frame.
                    if (Transition.Source!=null) Transition.Source=null;
                    if (elapsed>=duration) break;
                    await Task.Delay(TimeSpan.FromSeconds(Math.Min(.04,duration-elapsed)),token);
                    continue;
                }
                double time=first ? 0 : Math.Max(.000001,elapsed+latency);
                long started=Stopwatch.GetTimestamp();
                args["seconds"]=time;
                var frame=await core.Request<PreviewReply>(method,args);
                token.ThrowIfCancellationRequested();
                if (!first && clock.Paused) continue;
                if (frame.Kind=="raw") {
                    var image=reader.Read(frame);
                    if (Transition.Source!=image) Transition.Source=image;
                } else if (frame.Kind!="unchanged") break;
                if (first) {
                    if (frame.Clip_seconds is >0 and <=30) duration=frame.Clip_seconds.Value;
                    clipDuration=duration;
                    if (!Ending && frame.Clip_visual is >0) pictureEnd=Math.Min(duration,frame.Clip_visual.Value);
                    fps=Math.Clamp(frame.Clip_fps ?? 60,1,240);
                    await clock.Start(frame.Audio_path,player,token);
                    first=false;
                    redrawIntro();
                } else latency=latency*.75+Math.Min(.025,Stopwatch.GetElapsedTime(started).TotalSeconds)*.25;
                double wait=(Math.Floor(time*fps)+1)/fps-latency-clock.Seconds;
                if (wait>0) await Task.Delay(TimeSpan.FromSeconds(wait),token);
            }
        } catch (OperationCanceledException) { return false; }
          catch (Exception error) { if (!active.IsCancellationRequested) Report(Tr(error.Message)); }
        finally {
            if (active==transitionSource) { transitionClock=null; transitionSource=null; Transition.Source=null; Ending=false; }
        }
        return !active.IsCancellationRequested;
    }
}
