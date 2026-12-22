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
    private readonly Dictionary<double,(double Row,double Half,int Chain)> joints=[];
    private bool beamPass;
    private double beamFadeHeight;
    private byte[] pixels=[], background=[];
    private double[]? cachedEdges;
    private double cachedCursor,cachedBottom,cachedTravel,ratio;
    private ChartVisuals cachedVisuals;
    private bool cachedArt;
    private Stream? output;
    private double width,height,bufferWidth,bufferHeight,cursor,sx,sy,padding,above,originY;
    private int stride,rows;
    private bool sdvx;
    internal WriteableBitmap? Bitmap { get; private set; }

    internal void Resize(double w,double h,double scale,double under=0,double side=0,double over=0) {
        double full=h+under+over,wide=w+2*side;
        int nx=Math.Max(1,(int)Math.Round(wide*scale)),ny=Math.Max(1,(int)Math.Round(full*scale));
        if (full!=bufferHeight || wide!=bufferWidth || over!=above) cachedEdges=null;
        bufferWidth=wide; bufferHeight=full; above=over; sx=nx/wide; sy=ny/full;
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
    private int FirstRow(double top) => Math.Max(0,(int)Math.Ceiling((Math.Max(0,top)+originY)*sy-.5));
    private int LastRow(double bottom) => (int)Math.Ceiling(Math.Min(rows,(bottom+originY)*sy-.5));

    // Pixel centres belong to exactly one vertical interval, so dense control
    // points do not leave hairline seams or double the opacity at a joint.
    private void Strip(double a,double b,double c,double d,double top,double bottom,uint fill,double opacity=1) {
        if (bottom<=top || bottom<=0 || top+originY>=bufferHeight) return;
        double y0=(top+originY)*sy,dy=(bottom-top)*sy;
        int start=FirstRow(top),end=LastRow(bottom);
        if (end<=start) return;
        uint baseAlpha=(uint)Math.Round(opacity*256);
        double dl=(c-a)*sx/dy,dr=(d-b)*sx/dy;
        double l=(a+padding)*sx+(start+.5-y0)*dl,r=(b+padding)*sx+(start+.5-y0)*dr;
        var target=MemoryMarshal.Cast<byte,uint>(pixels);
        for (int y=start;y<end;y++,l+=dl,r+=dr) {
            double left=Math.Max(0,l),right=Math.Min(stride,r);
            if (right<=left) continue;
            uint alpha=RowOpacity(y,baseAlpha);
            if (alpha==0) continue;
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

    // Fade by projected row so every segment shares the same horizon,
    // even if the head of a curved laser has already reached the player.
    internal static double LaserFadeHeight(double width,double height) =>
        Math.Clamp(width*.035,height*.045,height*.085);

    internal static uint LaserOpacity(double row,double fadeHeight,uint alpha) {
        if (row>=fadeHeight) return alpha;
        double t=Math.Max(0,row/fadeHeight);
        return (uint)Math.Round(alpha*t*t*(3-2*t));
    }

    private uint RowOpacity(int y,uint alpha) =>
        beamPass ? LaserOpacity((y+.5)/sy-originY,beamFadeHeight,alpha) : alpha;

    // A start plate is 0.1 long in lane coordinates. Its projection and
    // the growth of a new turn depend on depth, independently of brightness.
    internal static (double Length,double Growth) LaserTip(double row,double height,double far,double radius) {
        double d=Math.Max(.001,far+(1-far)*row/height);
        double projected=.1*height*d*d/Math.Max(.001,far-.1*(1-far)*d);
        double t=Math.Clamp(row/(.18*height*d),0,1);
        return (Math.Min(2*radius*d,projected),t*t*(3-2*t));
    }

    private double Depth(double row) => sdvx ? 1-(1-ratio)*(cursor-row)/height : 1;
    private double X(double x,double y) => sdvx ? width/2+(x-width/2)*Depth(y) : x;

    private void Ribbon(double far,double near,double u,double v,double left,double right,uint fill,double opacity) =>
        Strip(X(far+left,u),X(far+right,u),X(near+left,v),X(near+right,v),u,v,fill,opacity);

    private double Trimmed(double row,double time,bool end,int chain) {
        double lead=0,trail=0;
        foreach (var (at,j) in joints) {
            if (j.Chain!=chain) continue;
            double half=j.Half-Math.Abs(row-j.Row)/3;
            if (at>time || at==time && end) lead=Math.Max(lead,half);
            else trail=Math.Max(trail,half);
        }
        return row+lead-trail;
    }

    private void Slam(double x0,double x1,double y,double radius,double h,int tone,SdvxSkin? skin,int state) {
        double lo=Math.Min(x0,x1)-radius,hi=Math.Max(x0,x1)+radius;
        int n=(int)Math.Round(Math.Abs(x1-x0)*2/radius,MidpointRounding.AwayFromZero);
        if (n<=35 && skin?[joinKeys[tone,state,n]] is {} joint) {
            // Align the openings to the real laser coordinates even when the
            // length falls between two precomputed turn textures.
            double units=n*.25,u=y-h,v=y+h;
            double wu=2*radius*Depth(u),wv=2*radius*Depth(v);
            double a=X(x1,u)-wu*(.5+(x1>x0 ? units : 0));
            double c=X(x0,v)-wv*(.5+(x1<x0 ? units : 0));
            Texture(joint,a,a+wu*(1+units),c,c+wv*(1+units),u,v,mirror:x1<x0);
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
        var plate=LaserTip(y,height,ratio,radius);
        y-=.04*plate.Length;
        double end=y+plate.Length;
        Texture(tag,X(x-radius,y),X(x+radius,y),X(x-radius,end),X(x+radius,end),y,end);
    }

    // One direction covers both turns. Mirror the texture coordinates per row.
    private static readonly string[,,] joinKeys=BuildJoinKeys();
    private static string[,,] BuildJoinKeys() {
        string[] suffixes=["lp","on","miss"];
        var keys=new string[4,3,36];
        for (int tone=0;tone<4;tone++)
        for (int lit=0;lit<3;lit++)
        for (int n=0;n<36;n++)
            keys[tone,lit,n]=$"notes_AD_0{tone}_join_{suffixes[lit]}_R_{n}";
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
                         double opacity=1,double split=0,double sourceTop=0,double sourceBottom=1,bool mirror=false) {
        if (bottom<=top || bottom<=0 || top+originY>=bufferHeight || opacity<=0) return;
        double y0=(top+originY)*sy,dy=(bottom-top)*sy;
        int start=FirstRow(top),end=LastRow(bottom);
        var target=MemoryMarshal.Cast<byte,uint>(pixels);
        uint baseAlpha=(uint)Math.Round(opacity*256);
        if (baseAlpha==0) return;
        for (int y=start;y<end;y++) {
            uint rowOpacity=RowOpacity(y,baseAlpha);
            if (rowOpacity==0) continue;
            double p=(y+.5-y0)/dy;
            double sourceP=sourceTop+p*(sourceBottom-sourceTop);
            double left=(a+(c-a)*p+padding)*sx,right=(b+(d-b)*p+padding)*sx;
            double sourceWidth=right-left;
            double half=split!=0 ? width*sx*Depth((y+.5)/sy-originY)*.5 : 0;
            double gap=half*split;
            left-=Math.Abs(gap);
            right+=Math.Abs(gap);
            if (sourceWidth<=0 || left>=stride || right<=0) continue;
            int first=Math.Max(0,(int)Math.Floor(left)),last=Math.Min(stride,(int)Math.Ceiling(right));
            var level=image;
            while (level.HalfWidth is {} next && next.Width>=sourceWidth) level=next;
            int w=level.Width,h=level.Height;
            var texels=level.Pixels;
            double step=w/sourceWidth,u=(first+.5-left)*step-.5;
            if (mirror) { u=w-1-u; step=-step; }
            double row=Math.Clamp(sourceP*h-.5,0,h-1);
            int row0=(int)row*w,row1=Math.Min(row0+w,(h-1)*w);
            uint fy=(uint)((row-(int)row)*256);
            double mid=stride/2d;
            for (int x=first;x<last;x++,u+=step) {
                double texcoord=u;
                if (gap!=0) {
                    double dx=x+.5-mid;
                    bool rightHalf=dx>=gap && dx<=gap+half;
                    if (!rightHalf && (dx< -gap-half || dx> -gap)) continue;
                    texcoord=(dx+(rightHalf ? -gap : gap))*step+(w-1)*.5;
                }
                double sample=Math.Clamp(texcoord,0,w-1);
                int x0=(int)sample,x1=Math.Min(x0+1,w-1);
                uint fx=(uint)((sample-x0)*256);
                uint src=Mix(texels[row0+x0],texels[row0+x1],256-fx,fx);
                if (fy!=0) src=Mix(src,Mix(texels[row1+x0],texels[row1+x1],256-fx,fx),256-fy,fy);
                if (src==0) continue;
                uint coverage=rowOpacity;
                if (x==first || x==last-1)
                    coverage=(uint)Math.Round(rowOpacity*(Math.Min(right,x+1)-Math.Max(left,x)));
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

    internal int Render(ChartTimeline data,ChartTuning tuning,ChartTrack notes,ChartTrack lasers,
        int[] tones,int[] slots,double[] edges,double time,double farRatio,ChartVisuals visual,bool art,SdvxSkin? skin=null,SdvxRun? run=null,
        double under=0,double projectedWidth=0,double projectedHeight=0,double offsetY=0,double fade=1,double travel=1) {
        sdvx=data.Sdvx;
        double newWidth=projectedWidth>0 ? projectedWidth : bufferWidth,newHeight=projectedHeight>0 ? projectedHeight : bufferHeight;
        if (newWidth!=width || newHeight!=height || offsetY!=originY) cachedEdges=null;
        width=newWidth; height=newHeight; originY=offsetY; padding=(bufferWidth-width)*.5;
        if (skin!=cachedSkin) { cachedSkin=skin; cachedEdges=null; }
        var laneImage=skin?["lane"];
        if (ratio!=farRatio) { cachedEdges=null; ratio=farRatio; }
        cursor=height*(1-tuning.Covers[2]/1000d);
        double top=tuning.Covers[0]*height/1000, bottom=cursor-tuning.Covers[1]*height/1000;
        under=Math.Min(under,.90*height/Math.Max(.001,Math.Abs(1-ratio)));
        double noteBottom=sdvx ? Math.Min(bufferHeight-originY,cursor+under) : bottom;
        double span=(sdvx ? 8*travel : 174000d/36000)/tuning.Speed(data);
        double beat=data.Beat(time),behind=-under*ratio/(height+(1-ratio)*under);
        double earlier=sdvx ? data.Seconds(beat+span*behind) : time;
        double start=Math.Max(0,Math.Min(time-.065,earlier)),end=data.Seconds(beat+span);
        double Y(double at) {
            double z=(data.Beat(at)-beat)/span;
            return cursor-height*(sdvx ? z/(ratio+(1-ratio)*Math.Clamp(z,behind,1)) : z);
        }
        bool effects=sdvx && tuning.ChartVisuals;
        double separation=width*visual.Split*.5*(laneImage is null ? 768d/544 : 1);
        double Edge(int i,bool endEdge=false) {
            bool right=i>2 || (i==2 && !endEdge);
            double pos=laneImage is null ? 4+(width-8)*edges[i] : width*(112+544*edges[i])/768;
            return pos+(right ? separation : -separation);
        }
        void Band(double a,double b,double y1,double y2,uint color,double opacity=1) {
            if (y2<=y1) return;
            if (!sdvx) Box(a,y1,b-a,y2-y1,color,opacity);
            else Strip(X(a,y1),X(b,y1),X(a,y2),X(b,y2),y1,y2,color,opacity);
        }
        double fillBottom=sdvx ? noteBottom : cursor;
        double wideDepth=Math.Max(ratio,Depth(fillBottom));
        double textureHeight=height*.99*wideDepth/Math.Max(.0005,Math.Abs(1-ratio));
        double TextureRow(double y) => Math.Clamp(1-(ratio>1 ? y : fillBottom-y)/textureHeight,0,1);
        if (cachedEdges!=edges || cachedCursor!=cursor || cachedBottom!=fillBottom || cachedTravel!=travel || cachedVisuals!=visual || cachedArt!=art) {
            MemoryMarshal.Cast<byte,uint>(pixels).Fill(sdvx ? 0u : 0xff10151fu);
            if ((visual.Clear>>24)!=0) Band(0,width,0,cursor,visual.Clear|0xff000000u,(visual.Clear>>24)/255d);
            double cut=visual.Lane==0 ? 0 : height*visual.LaneCut(ratio,travel,behind);
            double laneTop=visual.Lane>0 ? cut : 0,laneEnd=visual.Lane<0 ? cut : fillBottom;
            if (laneImage is not null) {
                double opacity=(visual.Tint>>24)/255d;
                double wide=width*wideDepth;
                Texture(laneImage,(width-wide)/2,(width+wide)/2,(width-wide)/2,(width+wide)/2,
                    laneTop,laneEnd,opacity,visual.Split,TextureRow(laneTop),TextureRow(laneEnd));
                if ((visual.Tint&0xffffff)!=0xffffff) {
                    for (int i=0;i<tones.Length;i++) Band(Edge(i),Edge(i+1,true),laneTop,laneEnd,visual.Tint|0xff000000u,opacity*.4);
                }
            } else {
                double opacity=(visual.Tint>>24)/255d*(art ? .72 : 1);
                for (int i=0;i<tones.Length;i++) {
                    Band(Edge(i),Edge(i+1,true),laneTop,laneEnd,laneColors[sdvx && i is 1 or 2 ? 1 : tones[i]],opacity);
                    if ((visual.Tint&0xffffff)!=0xffffff)
                        Band(Edge(i),Edge(i+1,true),laneTop,laneEnd,visual.Tint|0xff000000u,opacity*.4);
                    if (i>0) Band(Edge(i)-.5,Edge(i)+.5,laneTop,laneEnd,white,.17);
                }
                for (int side=0;side<2;side++) {
                    double x=side==0 ? -separation : width-4+separation;
                    Band(x,x+4,laneTop,laneEnd,sdvx ? laserColors[side] : silver,.86);
                    Band(x+1,x+2,laneTop,laneEnd,white,.7);
                }
            }
            Buffer.BlockCopy(pixels,0,background,0,pixels.Length);
            cachedCursor=cursor; cachedBottom=fillBottom; cachedTravel=travel; cachedEdges=edges; cachedVisuals=visual; cachedArt=art;
        } else Buffer.BlockCopy(background,0,pixels,0,pixels.Length);
        void DrawBars(double[] bars) {
            for (int bar=ChartTrack.LowerBound(bars,time);bar<bars.Length && bars[bar]<=end;bar++)
                DrawLine(Y(bars[bar]));
        }
        void DrawLine(double y) {
            if (skin?["line_01_shou"] is {} line) {
                double w=width*Depth(y)*(1+Math.Max(0,visual.Split)), left=(width-w)/2, h=Math.Max(1,width*Depth(y)*.021);
                Texture(line,left,left+w,left,left+w,y-h/2,y+h/2,.63);
            } else Band(4-Math.Max(0,separation),width-4+Math.Max(0,separation),y,y+1,white,.45);
        }
        if (time<0 && data.Lead_bars is {} lead) DrawBars(lead);
        DrawBars(effects ? data.Effect_bars ?? data.Bars : data.Bars);
        if (data.Tail_bars is { Length:>0 } tailBars && end>=tailBars[0]) DrawBars(tailBars);
        int pressed=0;
        double size=Math.Clamp(height*.016,3.5,9);
        void Cap(double a,double b,double y,double h,double faceWidth,uint color,bool fx,bool hold,bool tail=false,bool stacked=false,bool sound=false) {
            h=Math.Max(2,h*Depth(y));
            double left=X(a,y), w=X(b,y)-left;
            string chip=fx ? "notes_FX_chip" : "notes_BT_chip";
            string key=tail ? "notes_FX_long_end" : hold ? fx ? "notes_FX_long_st" : "notes_BT_long_st" :
                stacked ? "notes_BT_onFX" : sound ? "notes_FX_sound" : chip;
            if (tail && skin is not null && (!fx || skin[key] is null)) return;
            var sprite=skin?[key] ?? skin?[chip];
            if (sprite is not null) {
                h=Math.Max(1,faceWidth*Depth(y)*sprite.Height/(fx ? 272 : 136));
                double row=tail ? y-h : hold ? y : y-h/2;
                Texture(sprite,left,left+w,left,left+w,row,row+h);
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
        // Holds first, then FX chips crossing them, then the BT faces.
        for (int pass=sdvx ? 3 : 0;pass>=0;pass--) {
            foreach (var note in visible) {
                int lane=(int)note[2];
                bool fx=sdvx && lane>=4, hold=note[1]>note[0];
                if (note[1]<start || (sdvx && pass!=((hold ? 2 : 0)+(fx ? 1 : 0)))) continue;
                int col=fx ? (lane-4)*2 : slots[lane];
                if (col<0) continue;
                bool down=note[0]<=time, miss=sdvx && down && run?.Missed(lane,Math.Min(note[1],time))==true;
                if (down && !miss && note[1]>=time-.065) pressed|=(fx ? 3 : 1)<<col;
                double head=sdvx ? Y(note[0]) : Math.Min(cursor,Y(note[0])),tail=Y(note[1]);
                if (head<top-size || tail>noteBottom+size) continue;
                double min=Edge(col),max=Edge(col+(fx ? 2 : 1),true);
                double faceWidth=max-min;
                double inset=sdvx && skin!=null ? faceWidth*(fx ? 1d/272 : .5-(hold ? .07 : .085)/.1775) : .7;
                double a=min+inset,b=max-inset,h=fx ? size*1.3 : size;
                var color=colors[fx ? 3 : tones[col]];
                if (effects && down && !miss) {
                    double glow=note[1]>=time ? 1 : Math.Max(0,1-(time-note[1])/.065);
                    Band(a,b,cursor-height*.18,cursor,color,.12*glow);
                    Band(a,b,cursor-height*.07,cursor,white,.21*glow);
                }
                if (hold) {
                    double u=Math.Max(-size,tail),v=Math.Min(head,noteBottom);
                    string key=fx ? (!down ? "notes_FX_long_lp" : miss ? "notes_FX_long_offlp" : "notes_FX_long_onlp")
                                   : (!down ? "notes_BT_long_lp" : miss ? "notes_BT_long_offlp" : "notes_BT_long_onlp");
                    if ((skin?[key] ?? skin?[fx ? "notes_FX_long_lp" : "notes_BT_long_lp"]) is {} body)
                        Texture(body,X(a,u),X(b,u),X(a,v),X(b,v),u,v);
                    else {
                        Band(a,b,u,v,color,down && !miss ? .78 : .47);
                        Band(a,a+1.5,u,v,color); Band(b-1.5,b,u,v,color);
                    }
                    if (tail>-size) Cap(a,b,tail,h,faceWidth,color,fx,true,tail:true);
                }
                bool stacked=false;
                if (sdvx && !fx && !hold) {
                    while (fxIndex<visible.Length && visible[fxIndex][0]<=note[0]+.0005) {
                        var other=visible[fxIndex++];
                        int side=(int)other[2]-4;
                        if ((uint)side<2) fxEnd[side]=Math.Max(fxEnd[side],other[1]);
                    }
                    stacked=fxEnd[col/2]>=note[0]-.0005;
                }
                if (!sdvx || !down || (hold && head<=noteBottom)) {
                    bool sampled=fx && !hold && data.Fx_sounds is {} shots && lane-4<shots.Length && shots[lane-4].Contains(note[0]);
                    Cap(a,b,head,h,faceWidth,color,fx,hold,stacked:stacked,sound:sampled);
                }
            }
        }
        if (sdvx) {
            // The plate extends 0.1 ahead of the authored laser head.
            var segments=lasers.Visible(start,data.Seconds(beat+span*1.10));
            double radius=width*LaserHalfWidth;
            // Keep one cabinet texture running along the full beam. Restarting
            // its vertical UVs at each VOX point makes every bend look tiled.
            double Center(double x)=>radius+(width-2*radius)*x;
            beamFadeHeight=LaserFadeHeight(width,height);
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
                int next=ChartTrack.LowerBound(heads,Math.BitIncrement(time));
                double nextStart=next<heads.Length ? heads[next] : double.PositiveInfinity;
                double chainStart=next>0 ? heads[next-1] : double.NegativeInfinity;
                int chainEndIndex=EndIndex(chainStart);
                double chainEnd=chainEndIndex<ends.Length ? ends[chainEndIndex][0] : nextStart;
                int EndIndex(double at) {
                    int lo=0,hi=ends.Length;
                    while (lo<hi) {
                        int mid=(lo+hi)/2;
                        if (ends[mid][0]<at) lo=mid+1; else hi=mid;
                    }
                    return lo;
                }
                int Chain(double at)=>ChartTrack.LowerBound(heads,Math.BitIncrement(at));
                joints.Clear();
                foreach (var s in segments)
                    if (s[2]==side && s[0]==s[1]) {
                        double row=Y(s[0]);
                        if (row>=0 && row<=noteBottom+radius*3) {
                            var tip=LaserTip(row,height,ratio,radius);
                            double half=Math.Min(radius*Depth(row)*.825,tip.Length/2);
                            joints[s[0]]=(row,Math.Max(.01,half*tip.Growth),Chain(s[0]));
                        }
                    }
                int headIndex=ChartTrack.LowerBound(heads,start);
                foreach (var s in segments) {
                    if (s[2]!=side || s[1]<start) continue;
                    while (headIndex<heads.Length && heads[headIndex]<s[0]) headIndex++;
                    bool head=headIndex<heads.Length && heads[headIndex]==s[0];
                    if (head) headIndex++;
                    if (s[0]>end) {
                        if (tag is not null && head) {
                            double p=1-(data.Beat(s[0])-beat)/span;
                            double row=height*ratio*p/Math.Max(.001,1-(1-ratio)*p);
                            LaserHead(tag,Center(s[3]),row,radius);
                        }
                        continue;
                    }
                    bool lit=effects && time<=chainEnd && s[0]>=chainStart && s[0]<nextStart && (next>0 || s[0]<=time);
                    var line=ChartTimeline.VisibleLaser(s,Math.Min(earlier,time),end);
                    double a=Y(line.Start),b=Y(line.End);
                    if (a<top-radius || b>noteBottom+radius) continue;
                    double x0=Center(line.X0),x1=Center(line.X1);
                    if (s[0]==s[1]) {
                        if (!joints.TryGetValue(s[0],out var joint)) continue;
                        double half=joint.Half,tip=half*2.45;
                        if (tag is not null && head && s[0]>time) LaserHead(tag,x0,a+tip,radius);
                        int lo=EndIndex(s[0]);
                        if ((lit ? illuminated : straight) is {} tipTexture) {
                            if (head) Texture(tipTexture,X(x0-radius,a+half),X(x0+radius,a+half),
                                X(x0-radius,a+tip),X(x0+radius,a+tip),a+half,a+tip);
                            if (lo<ends.Length && ends[lo][0]==s[0])
                                Texture(tipTexture,X(x1-radius,a-tip),X(x1+radius,a-tip),
                                    X(x1-radius,a-half),X(x1+radius,a-half),a-tip,a-half);
                        }
                        Slam(x0,x1,a,radius,half,tone,skin,lit ? state : 0);
                        continue;
                    }
                    if (tag is not null && head && s[0]>time) LaserHead(tag,x0,a,radius);
                    int id=Chain(s[0]);
                    double upper=Trimmed(b,s[1],true,id),lower=Trimmed(a,s[0],false,id);
                    var ribbon=lit ? illuminated : straight;
                    void RunBand(double hi,double lo,double farX,double nearX) {
                        double u=Math.Max(hi,top-1),v=Math.Min(lo,noteBottom);
                        if (v<=u) return;
                        double At(double y) {
                            double p=(y-hi)/(lo-hi);
                            return width/2+((farX-width/2)*Depth(hi)*(1-p)+(nearX-width/2)*Depth(lo)*p)/Depth(y);
                        }
                        double far=At(u),near=At(v);
                        if (ribbon is not null) {
                            Texture(ribbon,X(far-radius,u),X(far+radius,u),X(near-radius,v),X(near+radius,v),u,v,
                                sourceTop:TextureRow(u),sourceBottom:TextureRow(v));
                            return;
                        }
                        Ribbon(far,near,u,v,-radius,radius,color,.75);
                        Ribbon(far,near,u,v,-radius,-radius*.68,white,.22);
                        Ribbon(far,near,u,v,radius*.68,radius,white,.22);
                        Ribbon(far,near,u,v,-radius,-radius*.93,white,.84);
                        Ribbon(far,near,u,v,radius*.93,radius,white,.84);
                    }
                    if (line.Start<time && time<line.End && upper<cursor && cursor<lower) {
                        double contact=x0+(x1-x0)*(time-line.Start)/(line.End-line.Start);
                        RunBand(upper,cursor,x1,contact);
                        RunBand(cursor,lower,contact,x0);
                    } else RunBand(upper,lower,x1,x0);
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
        if (!sdvx && cursor<height) Box(0,cursor,width,height-cursor,dark);
        for (int i=0;i<tones.Length;i++) {
            bool down=(pressed&(1<<i))!=0;
            if (down) Box(Edge(i),cursor-12,Edge(i+1,true)-Edge(i),12,colors[tones[i]],.38);
        }
        if (!sdvx) {
            Box(0,cursor-4,width,4,marker,.37);
            Box(0,cursor-2,width,2,marker);
            Box(0,cursor-1,width,1,white,.8);
        }
        if (sdvx && fade<1) {
            var target=MemoryMarshal.Cast<byte,uint>(pixels);
            uint alpha=(uint)Math.Round(256*fade);
            if (alpha==0) target.Clear();
            else for (int i=0;i<target.Length;i++) target[i]=Mix(target[i],0,alpha,0);
        }
        output!.Position=0;
        output.Write(pixels,0,pixels.Length);
        Bitmap!.Invalidate();
        return pressed;
    }
}
