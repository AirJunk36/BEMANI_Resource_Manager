using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;
using Microsoft.UI.Xaml.Media.Imaging;

namespace IIDXResourceViewer;

internal sealed partial class SdvxStage
{
    // The lane extension spins behind the rail, controller and lights.
    // Song information and the two VOL notices are in screen coordinates.
    internal readonly Canvas Impacts=new() { IsHitTestVisible=false };
    internal readonly Canvas Front=new() { IsHitTestVisible=false }, Hints=new() { IsHitTestVisible=false };
    private readonly Image shade=Layer(), tailLeft=Layer(), tailRight=Layer();
    private readonly RectangleGeometry progressClip=new(),leftClip=new(),rightClip=new();
    private readonly Border bed=new() { Background=new SolidColorBrush(Microsoft.UI.Colors.Black) };
    private readonly Image[] notices=[Layer(),Layer()],pointers=[Layer(),Layer()],
        rings=[Layer(),Layer()],glows=[Layer(),Layer()],flares=[Layer(),Layer()],
        spins=[Layer(),Layer()],slams=[Layer(),Layer()],releases=[Layer(),Layer()];
    private readonly List<Image> sweeps=[];
    private readonly Canvas railLights=new() { Clip=new RectangleGeometry() };
    private readonly Image[] words=Enumerable.Range(0,6).Select(_=>Layer()).ToArray();
    private readonly Image[] flashes=Enumerable.Range(0,6).Select(_=>Layer()).ToArray();
    private readonly Image[] deckLights=Enumerable.Range(0,8).Select(_=>Layer()).ToArray();
    private SdvxSkin.DeckPart?[]? deckParts;
    private static string[] Keys(string name,int count) => Enumerable.Range(0,count).Select(i=>name+i).ToArray();
    private static readonly string[][] hits=[Keys("hit_near_",56),Keys("hit_critical_",37),Keys("hit_scritical_",37),Keys("hit_error_",56)];
    private static readonly string[][] wordKeys=hits.Select(row=>row.Select(key=>"word_"+key).ToArray()).ToArray();
    private static readonly string[] rays=Keys("rays_",120),holds=Keys("hold_",30);
    private static readonly string[][] releaseKeys=[Keys("release_0_",50),Keys("release_1_",50)];
    private static readonly string[][] spinKeys=[Keys("spin_0_",288),Keys("spin_1_",288),Keys("spin_2_",30),Keys("spin_3_",30)];
    private static readonly string[][] slamKeys=[Keys("slam_0_",30),Keys("slam_1_",30)];
    private static readonly string[][] turnKeys=[Keys("turn_0_",80),Keys("turn_1_",80),Keys("turn_2_",80),Keys("turn_3_",80)];
    private static readonly string[] colors=["ef_cursor_sb","ef_cursor_sr","ef_cursor_sg","ef_cursor_sy"];
    private static readonly string[] cursors=["cursor_0","cursor_1","cursor_2","cursor_3"];
    private readonly Dictionary<Image,WriteableBitmap> frameBuffers=new();
    private readonly Dictionary<string,WriteableBitmap> lights=new();
    private double center,lineY,unit;
    private (double Width,double Height,double Far,double Split,uint Tint) previousTail;

    private static void Place(FrameworkElement view,double x,double y,double width,double height) {
        Canvas.SetLeft(view,x); Canvas.SetTop(view,y);
        view.Width=width; view.Height=height;
    }

    private void InstallField(SdvxSkin? skin) {
        tailLeft.Source=tailRight.Source=skin?["lane"]?.Image();
        shade.Source=skin?["lane_mask"]?.Image();
        judgement.Source=null;
        foreach (var image in sweeps) { image.Source=null; image.Tag=null; }
        previousTail=default;
        lights.Clear();
        foreach (var group in new[]{glows,flares,rings,pointers,flashes,notices,spins,slams,releases,words,deckLights})
            foreach (var image in group) { image.Source=null; image.Tag=null; }
        frameBuffers.Clear();
        if (skin is null) return;
        // Warm the small set of impact sprites before the first laser arrives.
        foreach (var key in colors.Concat(cursors).Concat(
            new[]{"io_eff_wa_l_10","io_eff_wa_R_10","hantei_line01","judgement","sweep_right","sweep_left"}))
            if (skin[key] is {} sprite) lights[key]=sprite.Image();
    }

    internal void Arrange(double w,double h,ChartTuning tuning) {
        if (Overlay.Children.Count==0) {
            progress.Clip=progressClip;
            tailLeft.Clip=leftClip; tailRight.Clip=rightClip;
            foreach (var item in new FrameworkElement[]{monitor,logo,bed,progress,title,track}) Overlay.Children.Add(item);
            Controller.Children.Add(tailLeft); Controller.Children.Add(tailRight);
            Front.Children.Add(shade);
            Front.Children.Add(console);
            foreach (var key in deckLights) Front.Children.Add(key);
            foreach (var group in new[]{flashes,words})
                foreach (var image in group) Impacts.Children.Add(image);
            foreach (var group in new[]{releases,slams})
                foreach (var image in group) Front.Children.Add(image);
            Front.Children.Add(judgement);
            Front.Children.Add(railLights);
            foreach (var group in new[]{rings,glows,flares,spins,pointers})
                foreach (var image in group) Front.Children.Add(image);
            foreach (var hint in notices) Hints.Children.Add(hint);
            Hints.Children.Add(hud);
            Hints.Children.Add(profileLayer);
            Controller.RenderTransform=laneCamera;
            Impacts.RenderTransform=impactCamera;
            Front.RenderTransform=deckCamera;
        }
        unit=w/1080; center=w/2;
        hudScale.ScaleX=hudScale.ScaleY=unit;
        Transition.Width=w; Transition.Height=h;
        double anchor=HasDeck ? tuning.TrackPosition/100 : .75;
        double top=Math.Max(0,h*(anchor-tuning.TrackLength/100));
        lineY=HasDeck ? h*anchor : h-24;
        laneCamera.CenterX=impactCamera.CenterX=deckCamera.CenterX=center;
        double banner=Math.Min(top,Skin?["gamehud_top"] is {} cap ? w*cap.Height/cap.Width : h*.166);
        Place(monitor,0,0,w,banner);
        double logoWidth=banner>45 ? Math.Min(w,(banner-26)*5.36) : 0;
        Place(logo,(w-logoWidth)/2,27,logoWidth,logoWidth/5.36);
        var visible=tuning.Display.ShowInfo && top>h*.17 && title.Source is not null && !hudParts.ContainsKey("title")
            ? Visibility.Visible : Visibility.Collapsed;
        title.Visibility=track.Visibility=progress.Visibility=bed.Visibility=visible;
        double x=72*unit,y=.128*h;
        barWidth=628*unit;
        foreach (var slot in new FrameworkElement[]{bed,progress}) Place(slot,x+162*unit,y+42*unit,barWidth,10*unit);
        Place(title,x,y,1002*unit,62*unit);
        track.FontSize=Math.Max(1,21*unit);
        Place(track,x+326*unit,y+10*unit,562*unit,28*unit);
        for (int side=0;side<2;side++) Place(notices[side],824*unit*side,h*1064/1920,256*unit,320*unit);
        bool authored=deckName=="@version" && Skin?["controller"]?.Width==1800;
        double deckScale=unit*tuning.DeckSize/100;
        double x0=-676,y0=-3,dw=1350,dh=710;
        if (authored) (x0,y0,dw,dh)=(-900,-19,1800,648);
        else if (Skin?.Layout.GetValueOrDefault("mount") is [double mx,double my,double mw,double mh])
            (x0,y0,dw,dh)=(mx,my,mw,mh);
        Place(console,center+x0*deckScale,lineY+y0*deckScale,dw*deckScale,dh*deckScale);
        deckParts=HasDeck ? Skin?.Deck(deckName ?? "") : null;
        var (panelScale,panelTop)=Skin?.DeckTransform(deckName ?? "") ?? (1d,0d);
        for (int i=0;i<deckLights.Length;i++) {
            if (deckParts?[i] is not {} part) { Show(deckLights[i],null); continue; }
            double sx=authored ? deckScale : console.Width*panelScale/1350;
            double sy=authored ? deckScale : console.Height*panelScale/710;
            double partX=Canvas.GetLeft(console)+console.Width/2+(part.X-(authored ? 600 : 599))*sx;
            double partY=authored ? lineY+(part.Y-121)*sy :
                Canvas.GetTop(console)+panelTop*console.Height/710+(part.Y-118)*sy;
            Place(deckLights[i],partX,partY,part.W*sx,part.H*sy);
        }
        string rail=HasDeck && lights.ContainsKey("judgement") ? "judgement" : "hantei_line01";
        judgement.Source=tuning.Display.ShowRail ? lights.GetValueOrDefault(rail) : null;
        if (Skin?[rail] is {} marker) {
            double span=rail=="judgement" ? marker.Width*unit : w*1.10;
            double thick=span*marker.Height/marker.Width;
            Place(judgement,center-span/2,lineY-thick/2,span,thick);
        }
        shade.Visibility=tailLeft.Visibility=tailRight.Visibility=HasDeck ? Visibility.Visible : Visibility.Collapsed;
        if (Skin?["lane_mask"] is {} mask)
            Place(shade,center-mask.Width*unit/2,lineY,mask.Width*unit,mask.Height*unit);
        previousTail=default;
    }

    private void LaneTail(double width,double height,double far,ChartVisuals visual,double laneAlpha) {
        if (!HasDeck || tailLeft.Source is null) return;
        double opacity=(visual.Tint>>24)/255d*laneAlpha*(1-Math.Min(1,Math.Abs(visual.Lane)));
        if (tailLeft.Opacity!=opacity) tailLeft.Opacity=tailRight.Opacity=opacity;
        double mask=opacity*Math.Max(0,Math.Cos((laneCamera.Rotation-deckCamera.Rotation)*Math.PI/180));
        if (shade.Opacity!=mask) shade.Opacity=mask;
        var state=(width,height,far,visual.Split,visual.Tint);
        if (state==previousTail) return;
        previousTail=state;
        double extra=(Skin?["lane_mask"]?.Height ?? 300)*unit;
        double depth=1+(1-far)*extra/height;
        double wide=width*depth,full=height*.95*depth/(1-far);
        double half=wide*(1-visual.Split)/2;
        double gap=width*(272d/768)*visual.Split;
        Place(tailLeft,center-half-gap,lineY+extra-full,2*half,full);
        Place(tailRight,center-half+gap,lineY+extra-full,2*half,full);
        double skew=Math.Atan(gap*(1-far)/height)*180/Math.PI;
        tailLeft.RenderTransform=new SkewTransform { CenterY=full-extra,AngleX=-skew };
        tailRight.RenderTransform=new SkewTransform { CenterY=full-extra,AngleX=skew };
        leftClip.Rect=new(0,full-extra,half,extra);
        rightClip.Rect=new(half,full-extra,half,extra);
    }

    // The two ends of the unrolled lane move equally and oppositely
    // under automatic tilt. The lane spins about the top, the deck about the rail.
    internal void Transform(double lane,double deck,double height,double dx,double dy) {
        static void SetPose(CompositeTransform camera,double pivot,double x,double y,double angle) {
            if (camera.CenterY!=pivot) camera.CenterY=pivot;
            if (camera.TranslateX!=x) camera.TranslateX=x;
            if (camera.TranslateY!=y) camera.TranslateY=y;
            if (camera.Rotation!=angle) camera.Rotation=angle;
        }
        SetPose(laneCamera,lineY-height,dx,dy,lane);
        SetPose(impactCamera,lineY-height,dx,dy,lane);
        SetPose(deckCamera,lineY,-dx,-dy,deck);
    }

    // Bind a reusable bitmap per light. The atlas may contain hundreds of
    // frames, but only the current frame of each visible light needs a surface.
    private WriteableBitmap? Show(Image view,string? key,SdvxSkin.Sprite? source=null) {
        if (view.Tag as string==key) return view.Source as WriteableBitmap;
        view.Tag=key;
        if (key is null) { view.Source=null; return null; }
        if (!lights.TryGetValue(key,out var sprite) && (source ?? Skin?[key]) is {} frame &&
            (frame.Pixels.Length!=1 || frame.Pixels[0]!=0))
            frameBuffers[view]=sprite=frame.Image(frameBuffers.GetValueOrDefault(view));
        if (view.Source!=sprite) view.Source=sprite;
        return sprite;
    }

    private void Light(Image view,string? key,double x,double w,double anchor,double alpha=1,
                       double height=0,bool mirror=false,SdvxSkin.Sprite? source=null) {
        if (Show(view,key,source) is not {} sprite) return;
        double h=height>0 ? height : w*sprite.PixelHeight/sprite.PixelWidth;
        // Keep the image's layout size stable as the effect pulses or flips.
        if (view.Width!=sprite.PixelWidth) view.Width=sprite.PixelWidth;
        if (view.Height!=sprite.PixelHeight) view.Height=sprite.PixelHeight;
        if (view.RenderTransform is not CompositeTransform offset)
            view.RenderTransform=offset=new CompositeTransform();
        double signed=mirror ? -w : w;
        offset.ScaleX=signed/sprite.PixelWidth;
        offset.ScaleY=h/sprite.PixelHeight;
        offset.TranslateX=x-signed/2;
        offset.TranslateY=lineY-h*anchor;
        if (view.Opacity!=alpha) view.Opacity=alpha;
    }

    private void Impact(Image view,string? key,double x,double shift=0,bool flip=false,int side=0,int color=-1) {
        if (key is not null && Skin?.Layout.GetValueOrDefault(key) is [double left,double top,double w,double h,double opacity] && h>0)
            Light(view,color<0 ? key : key+"_"+color,x+(left+w/2)*unit,w*unit,-(top+shift)/h,opacity,h*unit,flip,
                  color<0 ? null : Skin.NoticeFrame(key,side,color));
        else Show(view,null);
    }

    private void DeckLight(int slot,int frame) {
        if (deckParts?[slot] is {} part)
            Show(deckLights[slot],(uint)frame<part.Frames.Length ? part.Frames[frame] : null);
    }

    private void DrawButtons(ChartTrack notes,int[] slots,double time,bool enabled) {
        if (deckParts is null) return;
        Span<int> active=stackalloc int[6];
        active.Fill(-1);
        if (enabled) foreach (var note in notes.Visible(time-8d/120,time)) {
            int lane=(int)note[2],button=lane<4 ? slots[lane] : lane;
            if ((uint)button>=6 || run?.Missed(lane,Math.Min(time,note[1]))==true) continue;
            int tick=(int)((time-note[0])*120);
            active[button]=tick<8 ? tick : note[1]>=time ? 8+((tick-8)/4)%5 : -1;
        }
        for (int i=0;i<active.Length;i++) DeckLight(i,active[i]);
    }

    internal void DrawField(ChartTimeline data,ChartTuning tuning,ChartTrack notes,ChartTrack lasers,
        int[] slots,double time,double width,double height,double far,ChartVisuals visual,double laneAlpha=1) {
        if (Skin is null) return;
        LaneTail(width,height,far,visual,laneAlpha);
        bool enabled=tuning.ChartVisuals;
        DrawButtons(notes,slots,time,enabled);
        Span<int> pending=stackalloc int[2] { -1,-1 };
        for (int side=0;side<2;side++) {
            string? frame=null;
            double opacity=0;
            if (enabled && data.Laser_starts is {} heads && side<heads.Length)
                foreach (var clip in Skin.Notices)
                    if (clip.Side==side) {
                        frame=clip.At(heads[side],time,tuning.NoticeMS,out opacity);
                        if (frame is null || deckParts is null) continue;
                        int next=ChartTrack.LowerBound(heads[side],time);
                        double lead=tuning.NoticeMS>0 ? tuning.NoticeMS/1000d : clip.Lead;
                        if (next<heads[side].Length && heads[side][next]<=time+lead)
                            pending[side]=14+(int)(Math.Max(0,time+lead-heads[side][next])*30)%9;
                    }
            int tone=tuning.Lasers[side];
            var plate=frame is null ? null : Skin.NoticeFrame(frame,side,tone);
            Show(notices[side],frame is null ? null : frame+"_"+tone,plate);
            if (frame is not null) notices[side].Opacity=opacity;
        }
        Span<double> positions=stackalloc double[2] { double.NaN,double.NaN };
        Span<double> turns=stackalloc double[2];
        Span<int> turnFrames=stackalloc int[2] { -1,-1 };
        Span<bool> reverse=stackalloc bool[2] { false,false };
        bool vivid=theme?.Id==5;
        int duration=vivid ? 30 : 20;
        int sweepCount=0;
        double startX=center-490*unit,endX=center+490*unit;
        if (Skin.Layout.GetValueOrDefault("contacts") is [double l,double r]) {
            startX=center+l*unit; endX=center+r*unit;
        }
        var strip=turnEffects?.Layout.GetValueOrDefault("turn");
        bool rich=strip is [>0,>0,_,>0,>0];
        double life=rich ? strip![4]/strip[3] : duration/120d;
        ((RectangleGeometry)railLights.Clip).Rect=rich
            ? new(center-strip![0]*unit/2,lineY-strip[2]*unit,strip[0]*unit,strip[1]*unit)
            : new(startX-16*unit,lineY-65*unit,endX-startX+32*unit,130*unit);
        if (enabled) foreach (var laser in lasers.Visible(time-life,time)) {
            int side=(int)laser[2];
            if (run?.Missed(side+6,Math.Min(time,laser[1]))==true) continue;
            if (laser[1]>laser[0]) {
                if (time<=laser[1]) positions[side]=laser[3]+(laser[4]-laser[3])*(time-laser[0])/(laser[1]-laser[0]);
            } else {
                int step=(int)((time-laser[0])*120);
                if (laser[3]!=laser[4] && time>=laser[0]) {
                    bool right=laser[4]>laser[3];
                    var keys=turnKeys[tuning.Lasers[side]];
                    int tick=rich ? (int)((time-laser[0])*strip![3]) : -1;
                    if (sweepCount==sweeps.Count) {
                        var image=Layer();
                        railLights.Children.Add(image); sweeps.Add(image);
                    }
                    if ((uint)tick<keys.Length && turnEffects?[keys[tick]] is {} frame)
                        Light(sweeps[sweepCount++],keys[tick],center,strip![0]*unit,strip[2]/strip[1],
                              height:strip[1]*unit,mirror:right,source:frame);
                    else if ((uint)step<duration) {
                        double phase=(time-laser[0])*120/duration;
                        double progress=Math.Min(1,phase/.78);
                        double head=startX+(endX-startX)*(right ? progress : 1-progress);
                        Light(sweeps[sweepCount++],right ? "sweep_right" : "sweep_left",
                              head+(right ? -110 : 110)*unit,320*unit,.5,Math.Min(1,(1-phase)/.22),100*unit);
                    }
                }
                if ((uint)step>=duration) continue;
                turns[side]=laser[4];
                reverse[side]=!vivid && laser[4]<laser[3];
                turnFrames[side]=step;
                if (step<7) positions[side]=laser[4];
            }
        }
        for (int i=sweepCount;i<sweeps.Count;i++) Show(sweeps[i],null);
        double deckUnit=unit*tuning.DeckSize/100;
        double travel=width*(1-2*ChartSurface.LaserHalfWidth);
        for (int side=0;side<2;side++) {
            int color=tuning.Lasers[side];
            bool on=!double.IsNaN(positions[side]);
            double x=center+travel*(positions[side]-.5);
            double start=0;
            if (on && data.Laser_starts is {} chains && side<chains.Length) {
                var heads=chains[side];
                int first=ChartTrack.LowerBound(heads,Math.BitIncrement(time))-1;
                if (first>=0) start=heads[first];
            }
            int tick=(int)((time-start)*120);
            int knob=tick/4;
            DeckLight(side+6,!on ? pending[side] : knob<8 ? knob : 8+(knob-8)%6);
            // The glow travels with the laser. Only the ring is anchored to NEMSYS.
            if (on && !vivid && Skin.Layout.TryGetValue(rays[tick%120],out var ray) && ray.Length==8) {
                Light(glows[side],colors[color],x,ray[1]*unit,-ray[0]/ray[2],ray[3],ray[2]*unit);
                Light(flares[side],colors[color],x,ray[5]*unit,-ray[4]/ray[6],ray[7],ray[6]*unit);
            } else {
                Show(glows[side],null); Show(flares[side],null);
            }
            if (on && vivid && Skin.Layout.GetValueOrDefault("spin_"+side) is
                    [double w,double h,double anchor,double fps,double count] && count is >=1 and <=288) {
                string key=spinKeys[side][(int)(tick*fps/120)%(int)count];
                Light(spins[side],key+"_"+color,x,w*unit,anchor/h,height:h*unit,
                      source:Skin.NoticeFrame(key,side,color));
            } else Light(spins[side],on ? spinKeys[color][tick%30] : null,x,140*unit,58.8/126,height:126*unit);
            if (on && vivid)
                Light(pointers[side],cursors[side]+"_"+color,x,120*unit,.5,height:130*unit,
                      source:Skin.NoticeFrame(cursors[side],side,color));
            else Light(pointers[side],on ? cursors[color] : null,x,120*unit,.5,height:130*unit);
            Light(rings[side],on && HasDeck && deckParts?[6+side] is null ? (side==0 ? "io_eff_wa_l_10" : "io_eff_wa_R_10") : null,
                center+(side==0 ? -420 : 420)*deckUnit,352*deckUnit,72d/302);
            int turn=turnFrames[side];
            double corner=center+travel*(turns[side]-.5);
            string? turnKey=turn>=0 ? slamKeys[side][turn] : null;
            if (vivid) Light(slams[side],turnKey is null ? null : turnKey+"_"+color,corner,550*unit,.5,
                             height:400*unit,source:turnKey is null ? null : Skin.NoticeFrame(turnKey,side,color));
            else Impact(slams[side],turnKey,corner,flip:reverse[side],side:side,color:color);
            string? tail=null;
            double releaseX=0;
            if (enabled && !vivid && data.Laser_ends is {} ends && side<ends.Length) {
                var events=ends[side];
                int lo=0,hi=events.Length;
                while (lo<hi) {
                    int mid=(lo+hi)/2;
                    if (events[mid][0]<=time) lo=mid+1; else hi=mid;
                }
                if (lo>0) {
                    var end=events[lo-1];
                    int frame=(int)((time-end[0])*120);
                    if ((uint)frame<50 && run?.Missed(side+6,end[0])!=true) {
                        tail=releaseKeys[side][frame];
                        releaseX=center+travel*(end[1]-.5);
                    }
                }
            }
            Impact(releases[side],tail,releaseX,side:side,color:color);
        }
        Span<int> steps=stackalloc int[6],modes=stackalloc int[6],held=stackalloc int[6];
        held.Fill(-1);
        steps.Fill(-1);
        if (enabled && tuning.Display.ShowJudgment) foreach (var note in notes.Visible(time-hits[0].Length/120d,time)) {
            int lane=(int)note[2],step=(int)((time-note[0])*120);
            int mode=(run?.Grade(note[0],lane) ?? -1) switch {
                0=>2,1=>1,2=>0,3=>3,_=>tuning.Display.Judgment==3 ? 1 : tuning.Display.Judgment
            };
            bool down=note[1]>note[0] && time<=note[1];
            bool fail=down && run?.Missed(lane,time)==true;
            if (fail) mode=3;
            held[lane]=down && !fail && step>=32 ? step%30 : -1;
            modes[lane]=mode;
            steps[lane]=mode>=0 && (uint)step<hits[mode].Length ? step : -1;
        }
        for (int lane=0;lane<6;lane++) {
            bool fx=lane>=4;
            int col=fx ? (lane-4)*2 : slots[lane];
            double offset=(col+(fx ? 1 : .5))/4;
            double x=center+width*(544d/768)*(offset*(1-visual.Split)+(col>=2 ? visual.Split : 0)-.5);
            int step=steps[lane];
            int mode=modes[lane];
            string? burst=step>=0 && col>=0 ? hits[mode][step] : null;
            double shift=(3-tuning.Display.JudgmentPosition)*32;
            if (vivid) Light(flashes[lane],tuning.Display.JudgmentPosition>1 ? burst : null,x,424*unit,.5-shift/424);
            else Impact(flashes[lane],held[lane]>=0 && col>=0 ? holds[held[lane]] : burst,x);
            Impact(words[lane],step>=0 && col>=0 && tuning.Display.JudgmentPosition>1 ? wordKeys[mode][step] : null,x,shift);
        }
    }
}
