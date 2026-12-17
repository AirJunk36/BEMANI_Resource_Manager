using System.Runtime.InteropServices;
using System.Runtime.InteropServices.WindowsRuntime;
using Microsoft.UI.Xaml.Media.Imaging;

namespace IIDXResourceViewer;

// One reusable backing store keeps the number of XAML elements independent of
// the visible notes or the sample density of a curved laser.
internal sealed class ChartSurface : IDisposable
{
    private const uint white=0xffffffff, silver=0xffabb6c9, dark=0xff0c1019;
    private static readonly uint[] colors=[0xffe6edff,0xff447bff,0xffff3556,0xffff9525];
    private static readonly uint[] laserColors=[0xff21dfff,0xffff40c3];
    private static readonly uint[] laneColors=[0xff222639,0xff0c0f1c,0xff321b29];
    private readonly Dictionary<double,(double Row,double Half)> joints=[];
    private bool beamPass;
    private byte[] pixels=[], background=[];
    private double[]? cachedEdges;
    private double cachedCursor,ratio;
    private ChartVisuals cachedVisuals;
    private bool cachedArt;
    private Stream? output;
    private double width,height,cursor,sx,sy;
    private int stride,rows;
    private bool sdvx;
    internal WriteableBitmap? Bitmap { get; private set; }

    internal void Resize(double w,double h,double scale) {
        int nx=Math.Max(1,(int)Math.Round(w*scale)),ny=Math.Max(1,(int)Math.Round(h*scale));
        if (w!=width || h!=height) cachedEdges=null;
        width=w; height=h; sx=nx/w; sy=ny/h;
        if (nx==stride && ny==rows) return;
        Dispose();
        stride=nx; rows=ny;
        Bitmap=new WriteableBitmap(nx,ny);
        output=Bitmap.PixelBuffer.AsStream();
        pixels=new byte[checked(nx*ny*4)];
        background=new byte[pixels.Length];
    }

    public void Dispose() {
        output?.Dispose(); output=null; Bitmap=null;
        stride=rows=0; pixels=background=[]; cachedEdges=null; cachedSkin=null;
    }

    // Premultiplied BGRA over either a scene or the opaque IIDX canvas.
    private static uint Blend(uint dst,uint src,uint alpha) {
        uint back=256-alpha;
        const uint rb=0xff00ff,g=0xff00;
        uint coverage=(255u*alpha+(dst>>24)*back)>>8;
        return (coverage<<24) | ((((src&rb)*alpha+(dst&rb)*back)>>8)&rb)
                          | ((((src&g)*alpha+(dst&g)*back)>>8)&g);
    }

    private void Box(double x,double y,double w,double h,uint fill,double opacity=1) =>
        Strip(x,x+w,x,x+w,y,y+h,fill,opacity);

    // Pixel centres belong to exactly one vertical interval, so dense control
    // points do not leave hairline seams or double the opacity at a joint.
    private void Strip(double a,double b,double c,double d,double top,double bottom,uint fill,double opacity=1) {
        if (bottom<=top || bottom<=0 || top>=height) return;
        double y0=top*sy,dy=(bottom-top)*sy;
        int start=(int)Math.Ceiling(Math.Max(0,y0-.5)),end=(int)Math.Ceiling(Math.Min(rows,bottom*sy-.5));
        if (end<=start) return;
        uint alpha=(uint)Math.Round(opacity*256);
        double dl=(c-a)*sx/dy,dr=(d-b)*sx/dy;
        double l=a*sx+(start+.5-y0)*dl,r=b*sx+(start+.5-y0)*dr;
        var target=MemoryMarshal.Cast<byte,uint>(pixels);
        for (int y=start;y<end;y++,l+=dl,r+=dr) {
            double left=Math.Max(0,l),right=Math.Min(stride,r);
            if (right<=left) continue;
            int x=(int)left,z=(int)right;
            var row=target.Slice(y*stride,stride);
            if (x==z) {
                row[x]=Blend(row[x],fill,(uint)(alpha*(right-left)));
                continue;
            }
            if (x<left) {
                row[x]=Blend(row[x],fill,(uint)(alpha*(x+1-left)));
                x++;
            }
            if (z<right) row[z]=Blend(row[z],fill,(uint)(alpha*(right-z)));
            if (alpha==256) row[x..z].Fill(fill);
            else for (;x<z;x++) row[x]=Blend(row[x],fill,alpha);
        }
    }

    private double Depth(double row) => sdvx ? 1-(1-ratio)*(cursor-row)/height : 1;
    private double X(double x,double y) => sdvx ? width/2+(x-width/2)*Depth(y) : x;

    private void Ribbon(double far,double near,double u,double v,double left,double right,uint fill,double opacity) =>
        Strip(X(far+left,u),X(far+right,u),X(near+left,v),X(near+right,v),u,v,fill,opacity);

    private double Trimmed(double row,double time,bool end) {
        double lead=0,trail=0;
        foreach (var (at,j) in joints) {
            double half=j.Half-Math.Abs(row-j.Row)/3;
            if (at>time || at==time && end) lead=Math.Max(lead,half);
            else trail=Math.Max(trail,half);
        }
        return row+lead-trail;
    }

    private void Slam(double x0,double x1,double y,double radius,double h,int tone,SdvxSkin? skin,int state) {
        double lo=Math.Min(x0,x1)-radius,hi=Math.Max(x0,x1)+radius;
        int n=(int)Math.Clamp(Math.Round(Math.Abs(x1-x0)*2/radius,MidpointRounding.AwayFromZero),0,22);
        if (skin?[joinKeys[tone,state,x1<x0 ? 0 : 1,n]] is {} joint) {
            // The precomposed bend already includes the rim and both corners.
            Texture(joint,X(lo,y-h),X(hi,y-h),X(lo,y+h),X(hi,y+h),y-h,y+h);
            return;
        }
        var body=(state==1 ? skin?[turnsOn[tone]] : null) ?? skin?[turns[tone]];
        if (body is not null) {
            Texture(body,X(lo,y-h),X(hi,y-h),X(lo,y+h),X(hi,y+h),y-h,y+h);
        } else Ribbon(lo,lo,y-h,y+h,0,hi-lo,LaserPalette.Colors[tone],.76);
        double front=x1>x0 ? lo : lo+2*radius,back=x1>x0 ? lo+2*radius : lo;
        double run=Math.Abs(x1-x0);
        Ribbon(front,front,y-h,y-h+1.2,0,run,white,.78);
        Ribbon(back,back,y+h-1.2,y+h,0,run,white,.78);
        Ribbon(lo,lo,y-h,y+h,0,1.3,white,.78);
        Ribbon(hi,hi,y-h,y+h,-1.3,0,white,.78);
    }

    private void LaserHead(SdvxSkin.Sprite tag,double x,double y,double radius) {
        double half=radius*Depth(y);
        y-=.14*half+.3;
        double end=y+1.98*half;
        Texture(tag,X(x-radius,y),X(x+radius,y),X(x-radius,end),X(x+radius,end),y,end);
    }

    // Cache all four colors and 23 quarter-width intervals outside the render loop.
    private static readonly string[,,,] joinKeys=BuildJoinKeys();
    private static string[,,,] BuildJoinKeys() {
        string[] suffixes=["lp","on","miss"];
        var keys=new string[4,3,2,23];
        for (int tone=0;tone<4;tone++)
        for (int lit=0;lit<3;lit++)
        for (int direction=0;direction<2;direction++)
        for (int n=0;n<23;n++)
            keys[tone,lit,direction,n]=$"notes_AD_0{tone}_join_{suffixes[lit]}_{(direction==0 ? "L" : "R")}_{n}";
        return keys;
    }

    internal const double LaserHalfWidth=.0925;
    private static string[] LaserArt(string suffix) =>
        Enumerable.Range(0,4).Select(i=>$"notes_AD_0{i}_{suffix}").ToArray();
    private static readonly string[] turns=LaserArt("w_lp"),turnsOn=LaserArt("w_on"),
        ribbons=LaserArt("h_lp"),ribbonsOn=LaserArt("h_on"),ribbonsMiss=LaserArt("h_miss");
    private static readonly string[][] starts=[LaserArt("stL"),LaserArt("stR")];
    private SdvxSkin? cachedSkin;

    // The HDD textures are already premultiplied. Interpolate both edges
    // independently so the same rasterizer handles notes, holds and lasers.
    private static uint Mix(uint a,uint b,uint wa,uint wb) {
        const uint rb=0xff00ff;
        uint x=(((a&rb)*wa+(b&rb)*wb)>>8)&rb;
        uint y=((((a>>8)&rb)*wa+((b>>8)&rb)*wb)>>8)&rb;
        return x|(y<<8);
    }
    // Sum premultiplied light over both the note layer and the other laser.
    private static uint Light(uint dst,uint src,uint coverage) {
        uint Channel(int shift) => Math.Min(255u,(dst>>shift&255)+(((src>>shift&255)*coverage+128)>>8))<<shift;
        return Channel(24)|Channel(16)|Channel(8)|Channel(0);
    }

    private void Texture(SdvxSkin.Sprite image,double a,double b,double c,double d,double top,double bottom,
                         double opacity=1,double split=0) {
        if (bottom<=top || bottom<=0 || top>=height || opacity<=0) return;
        double y0=top*sy,dy=(bottom-top)*sy;
        int start=(int)Math.Ceiling(Math.Max(0,y0-.5)),end=(int)Math.Ceiling(Math.Min(rows,bottom*sy-.5));
        var target=MemoryMarshal.Cast<byte,uint>(pixels);
        uint opacity256=(uint)Math.Round(opacity*256);
        for (int y=start;y<end;y++) {
            double p=(y+.5-y0)/dy;
            double left=(a+(c-a)*p)*sx,right=(b+(d-b)*p)*sx;
            if (right<=left || left>=stride || right<=0) continue;
            int first=Math.Max(0,(int)Math.Floor(left)),last=Math.Min(stride,(int)Math.Ceiling(right));
            var level=image;
            while (level.HalfWidth is {} next && next.Width>=right-left) level=next;
            int w=level.Width,h=level.Height;
            var texels=level.Pixels;
            double step=w/(right-left),u=(first+.5-left)*step-.5;
            double row=Math.Clamp(p*h-.5,0,h-1);
            int row0=(int)row*w,row1=Math.Min(row0+w,(h-1)*w);
            uint fy=(uint)((row-(int)row)*256);
            double gap=split>0 ? (272d/768)*stride*split*Depth((y+.5)/sy) : 0;
            double mid=stride/2d;
            double half=split>0 ? Depth((y+.5)/sy)*stride*(1-split)*.5 : 0;
            for (int x=first;x<last;x++,u+=step) {
                double texcoord=u;
                if (gap>0) {
                    double dx=x+.5-mid;
                    if (Math.Abs(dx)<gap || Math.Abs(dx)>gap+half) continue;
                    texcoord=(dx-Math.CopySign(gap,dx))*step/(1-split)+(w-1)*.5;
                }
                double sample=Math.Clamp(texcoord,0,w-1);
                int x0=(int)sample,x1=Math.Min(x0+1,w-1);
                uint fx=(uint)((sample-x0)*256);
                uint src=Mix(texels[row0+x0],texels[row0+x1],256-fx,fx);
                if (fy!=0) src=Mix(src,Mix(texels[row1+x0],texels[row1+x1],256-fx,fx),256-fy,fy);
                if (src==0) continue;
                uint coverage=opacity256;
                if (x==first || x==last-1)
                    coverage=(uint)Math.Round(opacity256*(Math.Min(right,x+1)-Math.Max(left,x)));
                int dest=y*stride+x;
                if (beamPass) target[dest]=Light(target[dest],src,coverage);
                else {
                    uint alpha=src>>24;
                    uint back=256-(((alpha+(alpha>>7))*coverage)>>8);
                    target[dest]=back==0 ? src : Mix(src,target[dest],coverage,back);
                }
            }
        }
    }

    private void FadeHorizon() {
        var target=MemoryMarshal.Cast<byte,uint>(pixels);
        int count=(int)Math.Ceiling(rows*.08);
        for (int y=0;y<count;y++) {
            double t=(y+.5)/count;
            uint fade=(uint)(t*t*(3-2*t)*256);
            var line=target.Slice(y*stride,stride);
            for (int x=0;x<line.Length;x++) line[x]=Mix(line[x],0,fade,0);
        }
    }

    internal int Render(ChartTimeline data,ChartTuning tuning,ChartTrack notes,ChartTrack lasers,
        int[] tones,int[] slots,double[] edges,double time,double farRatio,ChartVisuals visual,bool art,SdvxSkin? skin=null,SdvxRun? run=null) {
        sdvx=data.Sdvx;
        if (skin!=cachedSkin) { cachedSkin=skin; cachedEdges=null; }
        var laneImage=skin?["lane"];
        if (ratio!=farRatio) { cachedEdges=null; ratio=farRatio; }
        cursor=height*(1-tuning.Covers[2]/1000d);
        double top=tuning.Covers[0]*height/1000, bottom=cursor-tuning.Covers[1]*height/1000;
        double span=(sdvx ? 8 : 174000d/36000)/tuning.Speed(data);
        double beat=data.Beat(time),start=Math.Max(0,time-.065),end=data.Seconds(beat+span);
        double Y(double at) {
            double z=(data.Beat(at)-beat)/span;
            return cursor-height*(sdvx ? z/(ratio+(1-ratio)*Math.Max(0,z)) : z);
        }
        bool effects=sdvx && tuning.ChartVisuals;
        double Edge(int i,bool endEdge=false) {
            double shift=i>2 || (i==2 && !endEdge) ? visual.Split : 0;
            double pos=edges[i]*(1-visual.Split)+shift;
            return laneImage is null ? 4+(width-8)*pos : width*(112+544*pos)/768;
        }
        void Band(double a,double b,double y1,double y2,uint color,double opacity=1) {
            if (y2<=y1) return;
            if (!sdvx) Box(a,y1,b-a,y2-y1,color,opacity);
            else Strip(X(a,y1),X(b,y1),X(a,y2),X(b,y2),y1,y2,color,opacity);
        }
        if (cachedEdges!=edges || cachedCursor!=cursor || cachedVisuals!=visual || cachedArt!=art) {
            MemoryMarshal.Cast<byte,uint>(pixels).Fill(sdvx ? 0u : 0xff10151fu);
            if ((visual.Clear>>24)!=0) Band(0,width,0,cursor,visual.Clear|0xff000000u,(visual.Clear>>24)/255d);
            double laneAlpha=1-Math.Min(1,Math.Abs(visual.Lane));
            if (laneImage is not null) {
                double opacity=laneAlpha*(visual.Tint>>24)/255d;
                Texture(laneImage,0,width,0,width,cursor-cursor*.95/(1-ratio),cursor,opacity,visual.Split);
                if ((visual.Tint&0xffffff)!=0xffffff) {
                    for (int i=0;i<tones.Length;i++) Band(Edge(i),Edge(i+1,true),0,cursor,visual.Tint|0xff000000u,opacity*.4);
                }
            } else {
                double opacity=laneAlpha*(visual.Tint>>24)/255d*(art ? .72 : 1);
                for (int i=0;i<tones.Length;i++) {
                    Band(Edge(i),Edge(i+1,true),0,cursor,laneColors[sdvx && i is 1 or 2 ? 1 : tones[i]],opacity);
                    if ((visual.Tint&0xffffff)!=0xffffff)
                        Band(Edge(i),Edge(i+1,true),0,cursor,visual.Tint|0xff000000u,opacity*.4);
                    if (i>0) Band(Edge(i)-.5,Edge(i)+.5,0,cursor,white,.17);
                }
                for (int side=0;side<2;side++) {
                    double x=side==0 ? 0 : width-4;
                    Band(x,x+4,0,cursor,sdvx ? laserColors[side] : silver,.86);
                    Band(x+1,x+2,0,cursor,white,.7);
                }
            }
            Buffer.BlockCopy(pixels,0,background,0,pixels.Length);
            cachedCursor=cursor; cachedEdges=edges; cachedVisuals=visual; cachedArt=art;
        } else Buffer.BlockCopy(background,0,pixels,0,pixels.Length);
        void DrawBars(double[] bars) {
            for (int bar=ChartTrack.LowerBound(bars,time);bar<bars.Length && bars[bar]<=end;bar++)
                DrawLine(Y(bars[bar]));
        }
        void DrawLine(double y) {
            if (skin?["line_01_shou"] is {} line) {
                double w=width*Depth(y), left=(width-w)/2, h=Math.Max(1,w*.021);
                Texture(line,left,left+w,left,left+w,y-h/2,y+h/2,.63);
            } else Band(4,width-4,y,y+1,white,.45);
        }
        if (time<0 && data.Lead_bars is {} lead) DrawBars(lead);
        DrawBars(effects ? data.Effect_bars ?? data.Bars : data.Bars);
        if (data.Tail_bars is { Length:>0 } tailBars && end>=tailBars[0]) DrawBars(tailBars);
        int pressed=0;
        double size=Math.Clamp(height*.016,3.5,9);
        void Cap(double a,double b,double y,double h,double faceWidth,uint color,bool fx,bool hold,bool tail=false,bool stacked=false) {
            h=Math.Max(2,h*Depth(y));
            double left=X(a,y), w=X(b,y)-left;
            string chip=fx ? "notes_FX_chip" : "notes_BT_chip";
            string key=tail ? "notes_FX_long_end" : hold ? fx ? "notes_FX_long_st" : "notes_BT_long_st" :
                stacked ? "notes_BT_onFX" : chip;
            if (tail && skin is not null && (!fx || skin[key] is null)) return;
            var sprite=skin?[key] ?? skin?[chip];
            if (sprite is not null) {
                // Share face height across adjacent BT chips and their on-FX variants.
                h=Math.Max(1,faceWidth*Depth(y)*.17/.1775*30/136*(fx ? 1.2 : 1));
                Texture(sprite,left,left+w,left,left+w,y-h/2,y+h/2);
                return;
            }
            Box(left,y-h/2,w,h,color,1);
            Box(left,y-h/2,w,1,white,.88);
            Box(left,y+h*.25,w,h*.25,dark,.4);
        }
        var visible=notes.Visible(start,end);
        // Events are sorted by onset. Remember both FX lanes while scanning
        // the upper layer, including chords whose BT event sorts before FX.
        int fxIndex=0;
        Span<double> fxEnd=stackalloc double[2] { -1,-1 };
        for (int pass=sdvx ? 1 : 0;pass>=0;pass--) {
            foreach (var note in visible) {
                int lane=(int)note[2]; bool fx=sdvx && lane>=4;
                if (note[1]<start || fx!=(pass==1)) continue;
                int col=fx ? (lane-4)*2 : slots[lane];
                if (col<0) continue;
                bool down=note[0]<=time, miss=sdvx && down && run?.Missed(lane,Math.Min(note[1],time))==true;
                if (down && !miss) pressed|=(fx ? 3 : 1)<<col;
                double head=Math.Min(cursor,Y(note[0])),tail=Y(note[1]);
                if (head<top-size || tail>bottom+size) continue;
                double min=Edge(col),max=Edge(col+(fx ? 2 : 1),true);
                double faceWidth=(max-min)*(fx ? .5 : 1);
                double inset=sdvx && skin!=null ? (max-min)*(fx ? 1d/272 : .5-(note[1]>note[0] ? .07 : .085)/.1775) : .7;
                double a=min+inset,b=max-inset,h=fx ? size*1.3 : size;
                var color=colors[fx ? 3 : tones[col]];
                if (effects && down && !miss) {
                    double glow=note[1]>=time ? 1 : Math.Max(0,1-(time-note[1])/.065);
                    Band(a,b,cursor-height*.18,cursor,color,.12*glow);
                    Band(a,b,cursor-height*.07,cursor,white,.21*glow);
                }
                if (note[1]>note[0]) {
                    double u=Math.Max(-size,tail);
                    string hold=fx ? (!down ? "notes_FX_long_lp" : miss ? "notes_FX_long_offlp" : "notes_FX_long_onlp")
                                   : (!down ? "notes_BT_long_lp" : miss ? "notes_BT_long_offlp" : "notes_BT_long_onlp");
                    if ((skin?[hold] ?? skin?[fx ? "notes_FX_long_lp" : "notes_BT_long_lp"]) is {} body)
                        Texture(body,X(a,u),X(b,u),X(a,head),X(b,head),u,head);
                    else {
                        Band(a,b,u,head,color,down && !miss ? .78 : .47);
                        Band(a,a+1.5,u,head,color); Band(b-1.5,b,u,head,color);
                    }
                    if (tail>-size) Cap(a,b,tail,h,faceWidth,color,fx,true,tail:true);
                }
                bool stacked=false;
                if (sdvx && !fx) {
                    while (fxIndex<visible.Length && visible[fxIndex][0]<=note[0]+.0005) {
                        var other=visible[fxIndex++];
                        int side=(int)other[2]-4;
                        if ((uint)side<2) fxEnd[side]=Math.Max(fxEnd[side],other[1]);
                    }
                    stacked=fxEnd[col/2]>=note[0]-.0005;
                }
                if (!sdvx || !down) Cap(a,b,head,h,faceWidth,color,fx,note[1]>note[0],stacked:stacked);
            }
        }
        if (sdvx) {
            var segments=lasers.Visible(start,end);
            double radius=width*LaserHalfWidth;
            double Center(double x)=>radius+(width-2*radius)*x;
            beamPass=true;
            for (int side=0;side<2;side++) {
                int tone=tuning.Lasers[side];
                uint color=LaserPalette.Colors[tone];
                var straight=skin?[ribbons[tone]];
                int state=ChartTimeline.HeldLaser(time,run?.Missed(side+6,time)==true);
                var illuminated=state==0 ? straight : skin?[(state==2 ? ribbonsMiss : ribbonsOn)[tone]] ?? straight;
                var tag=skin?[starts[side][tone]];
                double[] heads=data.Laser_starts is {} chains && side<chains.Length ? chains[side] : [];
                double[][] ends=data.Laser_ends is {} tails && side<tails.Length ? tails[side] : [];
                int headIndex=ChartTrack.LowerBound(heads,Math.BitIncrement(time));
                double nextStart=headIndex<heads.Length ? heads[headIndex] : double.PositiveInfinity;
                double through=time;
                joints.Clear();
                foreach (var s in segments)
                    if (s[2]==side && s[0]==s[1] && s[0]>=time) {
                        double row=Y(s[0]);
                        joints[s[0]]=(row,Math.Max(2,radius*Depth(row)*.825));
                    }
                foreach (var s in segments) {
                    if (s[2]!=side || s[1]<time) continue;
                    // Carry the on texture over every connected curve segment
                    // and slam. A gap on this side ends the illuminated group.
                    bool lit=effects && s[0]<nextStart && s[0]<=through+.00001;
                    if (lit) through=Math.Max(through,s[1]);
                    double a=Y(s[0]),b=Y(s[1]);
                    if (a<top-radius || b>bottom+radius) continue;
                    double x0=Center(s[3]),x1=Center(s[4]);
                    while (headIndex<heads.Length && heads[headIndex]<s[0]) headIndex++;
                    bool head=headIndex<heads.Length && heads[headIndex]==s[0];
                    while (headIndex<heads.Length && heads[headIndex]==s[0]) headIndex++;
                    if (s[0]==s[1]) {
                        double half=joints[s[0]].Half,tip=half*2.45;
                        int lo=0,hi=ends.Length;
                        while (lo<hi) {
                            int mid=(lo+hi)/2;
                            if (ends[mid][0]<s[0]) lo=mid+1; else hi=mid;
                        }
                        if ((lit ? illuminated : straight) is {} tipTexture) {
                            if (head) Texture(tipTexture,X(x0-radius,a+half),X(x0+radius,a+half),
                                X(x0-radius,a+tip),X(x0+radius,a+tip),a+half,a+tip);
                            if (lo<ends.Length && ends[lo][0]==s[0])
                                Texture(tipTexture,X(x1-radius,a-tip),X(x1+radius,a-tip),
                                    X(x1-radius,a-half),X(x1+radius,a-half),a-tip,a-half);
                        }
                        Slam(x0,x1,a,radius,half,tone,skin,lit ? state : 0);
                        if (tag is not null && head) LaserHead(tag,x0,a+tip,radius);
                        continue;
                    }
                    if (tag is not null && head) LaserHead(tag,x0,a,radius);
                    double upper=Trimmed(b,s[1],true),lower=Trimmed(a,s[0],false);
                    double u=Math.Max(upper,top-1),v=Math.Min(lower,cursor);
                    if (v<=u) continue;
                    if (lower>cursor) {
                        x0+=(x1-x0)*(time-s[0])/(s[1]-s[0]);
                        lower=cursor;
                    }
                    double At(double y) {
                        double p=(y-lower)/(upper-lower);
                        return width/2+((x0-width/2)*Depth(lower)*(1-p)+(x1-width/2)*Depth(upper)*p)/Depth(y);
                    }
                    double far=At(u),near=At(v);
                    if ((lit ? illuminated : straight) is {} ribbon) {
                        Texture(ribbon,X(far-radius,u),X(far+radius,u),X(near-radius,v),X(near+radius,v),u,v);
                        continue;
                    }
                    Ribbon(far,near,u,v,-radius,radius,color,.75);
                    Ribbon(far,near,u,v,-radius,-radius*.68,white,.22);
                    Ribbon(far,near,u,v,radius*.68,radius,white,.22);
                    Ribbon(far,near,u,v,-radius,-radius*.93,white,.84);
                    Ribbon(far,near,u,v,radius*.93,radius,white,.84);
                }
            }
            beamPass=false;
        }
        if (effects && skin?["slam_0_0"] is null) {
            double radius=width*LaserHalfWidth;
            foreach (var laser in lasers.Visible(time-.125,time)) {
                if (laser[0]!=laser[1] || laser[0]<time-.125 || laser[0]>time || run?.Missed(6+(int)laser[2],laser[0])==true) continue;
                double glow=1-(time-laser[0])/.125, x=(width-2*radius)*laser[4];
                Box(x,cursor-6,2*radius,9,LaserPalette.Colors[tuning.Lasers[(int)laser[2]]],glow*.74);
                Box(x,cursor-3,2*radius,3,white,glow*.85);
            }
        }
        var marker=sdvx ? laserColors[0] : colors[2];
        if (tones.Length==16) Box(width/2-1,0,2,cursor,silver);
        if (top>0) {
            Box(0,0,width,top,dark);
            Box(X(4,top),top-2,X(width-4,top)-X(4,top),2,marker);
        }
        if (bottom<cursor) {
            Box(0,bottom,width,cursor-bottom,dark);
            Box(X(4,bottom),bottom,X(width-4,bottom)-X(4,bottom),2,marker);
        }
        if (cursor<height) Box(0,cursor,width,height-cursor,dark);
        for (int i=0;i<tones.Length;i++) {
            bool down=(pressed&(1<<i))!=0;
            if (down) Box(Edge(i),cursor-12,Edge(i+1,true)-Edge(i),12,colors[tones[i]],.38);
        }
        if ((!sdvx || tuning.Display.ShowRail) && skin?["hantei_line01"] is null) {
            Box(0,cursor-4,width,4,marker,.37);
            Box(0,cursor-2,width,2,marker);
            Box(0,cursor-1,width,1,white,.8);
        }
        if (sdvx) FadeHorizon();
        output!.Position=0;
        output.Write(pixels,0,pixels.Length);
        Bitmap!.Invalidate();
        return pressed;
    }
}
