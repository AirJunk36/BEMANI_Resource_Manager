using Microsoft.UI.Xaml.Media.Imaging;
using System.Runtime.InteropServices.WindowsRuntime;

namespace IIDXResourceViewer;

internal sealed record SdvxTheme(int Id,string Key,bool Has_controller,bool Lane_only,string? Turn_key=null);
internal sealed record DeckCue(double Time,string Name);
internal sealed record SdvxCatalog(string Audio,string Chart,string Background,string Default_deck,
    string[] Actors,string[] Backgrounds,string[] Models,string[] Decks,string Deck_dir,DeckCue[] Deck_events,
    SdvxTheme[] Themes,string Title,Dictionary<string,string>? Deck_titles=null,int Difficulty=0) {
    internal SdvxTheme? Theme(int version) => Themes.FirstOrDefault(v=>v.Id==version) ?? Themes.FirstOrDefault();
}

internal sealed class SdvxSkin
{
    internal sealed record Notice(int Side,int Loop,int Out,double Fps,string[] Frames)
    {
        internal double Lead => 2*Out/Fps;
        internal string? At(double[] starts,double time,int leadMS,out double opacity) {
            opacity=0;
            if (leadMS<0 || Fps<=0 || Loop<0 || Out<=Loop || Out>Frames.Length) return null;
            double tail=2*(Frames.Length-Out)/Fps;
            int next=ChartTrack.LowerBound(starts,time-tail);
            if (next<starts.Length && starts[next]<=time-tail) next++;
            if (next==starts.Length) return null;
            double left=starts[next]-time,lead=leadMS==0 ? Lead : leadMS/1000d;
            if (left>lead || left<=-tail) return null;
            double t=Math.Clamp(Math.Min(left+tail,lead-left)/Math.Min(.11,lead*.4),0,1);
            opacity=t*t*(3-2*t);
            int i;
            if (left<=0) i=Out+(int)(-left*Fps/2);
            else {
                int loops=leadMS==0 ? 2 : Math.Max(1,(int)Math.Round((lead*Fps-2*Loop)/(Out-Loop),MidpointRounding.AwayFromZero));
                int ticks=2*Loop+loops*(Out-Loop);
                int tick=Math.Min(ticks-1,(int)((lead-left)/lead*ticks));
                i=tick<2*Loop ? tick/2 : Loop+(tick-2*Loop)%(Out-Loop);
            }
            return (uint)i<Frames.Length ? Frames[i] : null;
        }
    }
    internal sealed record Atlas(string Key,string Path,Dictionary<string,int[]> Sprites,string[] Warnings,Notice[]? Notices=null,
        Dictionary<string,double[]>? Layout=null,int Version=0,double Ready_seconds=0,
        double End_seconds=0,Dictionary<string,double>? End_durations=null,
        Dictionary<string,double[]>? Deck_boxes=null,Dictionary<string,string>? Deck_styles=null,
        ProfileChoice[]? Avatars=null,ProfileChoice[]? Ranks=null,int Avatar=1,int Rank=0,
        ProfileChoice[]? Crews=null,int Crew=-1,double[]? Chart_radar=null,
        ProfileChoice[]? Titles=null,int Title_id=-1);
    internal sealed record DeckPart(double X,double Y,double W,double H,string[] Frames);
    private readonly Dictionary<string,DeckPart?[]> deckParts=[];
    private readonly Dictionary<string,string>? deckStyles;
    private readonly Dictionary<string,double[]>? deckBoxes;
    internal (double Scale,double Top) DeckTransform(string name) =>
        deckBoxes?.GetValueOrDefault(name) is [double scale,double top,_,_] && scale>0 ? (scale,top) : (1,0);
    internal DeckPart?[]? Deck(string name) =>
        deckParts.GetValueOrDefault(deckStyles?.GetValueOrDefault(name) ?? "v") ?? deckParts.GetValueOrDefault("v");
    internal readonly Notice[] Notices;
    internal readonly Dictionary<string,double[]> Layout;
    internal sealed record Sprite(int Width,int Height,uint[] Pixels)
    {
        internal Sprite? HalfWidth { get; private set; }

        // Filter thin horizontal features before projecting at a steep angle.
        // A 138-pixel BT rail can be less than ten pixels wide at the horizon.
        internal void PreparePerspective() {
            var src=this;
            while (src.Width>=24) {
                int w=src.Width/2;
                var pixels=GC.AllocateUninitializedArray<uint>(w*src.Height);
                if ((src.Width&1)==0) {
                    for (int i=0;i<pixels.Length;i++) {
                        uint a=src.Pixels[2*i],b=src.Pixels[2*i+1];
                        pixels[i]=(a&b)+(((a^b)&0xfefefefe)>>1);
                    }
                } else {
                    // Odd sizes (138 → 69 → 34) span three source texels.
                    // Preserve both outer edges and never cross a scanline.
                    const uint rb=0xff00ff;
                    for (int x=0;x<w;x++) {
                        uint l=(uint)((w-x)*256/src.Width),r=(uint)((x+1)*256/src.Width),m=256-l-r;
                        for (int i=x,j=x*2;i<pixels.Length;i+=w,j+=src.Width) {
                            uint a=src.Pixels[j],b=src.Pixels[j+1],c=src.Pixels[j+2];
                            uint low=(((a&rb)*l+(b&rb)*m+(c&rb)*r)>>8)&rb;
                            uint high=(((a>>8)&rb)*l+((b>>8)&rb)*m+((c>>8)&rb)*r)&(rb<<8);
                            pixels[i]=low|high;
                        }
                    }
                }
                src=src.HalfWidth=new(w,src.Height,pixels);
            }
        }

        internal WriteableBitmap Image(WriteableBitmap? current=null) {
            var bitmap=current is not null && current.PixelWidth==Width && current.PixelHeight==Height
                ? current : new WriteableBitmap(Width,Height);
            using (var output=bitmap.PixelBuffer.AsStream())
                output.Write(System.Runtime.InteropServices.MemoryMarshal.AsBytes(Pixels.AsSpan()));
            bitmap.Invalidate();
            return bitmap;
        }
    }
    private readonly Dictionary<string,Sprite> images=new();
    internal Sprite? this[string name] => images.GetValueOrDefault(name);
    private readonly int[] noticeTint=[-1,-1];
    private readonly Dictionary<string,Sprite>[] noticeImages=[new(),new()];
    internal Sprite? NoticeFrame(string key,int side,int tone) {
        if (tone==side || this[key] is not {} source) return this[key];
        if (this[key+"_"+tone] is {} plate) return plate;
        var cache=noticeImages[side];
        if (noticeTint[side]!=tone) { cache.Clear(); noticeTint[side]=tone; }
        if (cache.TryGetValue(key,out var cached)) return cached;
        uint rgb=LaserPalette.Colors[tone];
        var pixels=GC.AllocateUninitializedArray<uint>(source.Pixels.Length);
        for (int i=0;i<pixels.Length;i++) {
            uint a=source.Pixels[i],b=a&255,g=(a>>8)&255,r=(a>>16)&255;
            uint low=Math.Min(b,Math.Min(g,r)),delta=Math.Max(b,Math.Max(g,r))-low;
            pixels[i]=delta<4 ? a : (a&0xff000000)
                | (low+(delta*(rgb&255)+127)/255)
                | (low+(delta*((rgb>>8)&255)+127)/255)<<8
                | (low+(delta*((rgb>>16)&255)+127)/255)<<16;
        }
        return cache[key]=new Sprite(source.Width,source.Height,pixels);
    }
    // Access the LRU from the UI thread only. Decoding does not touch XAML.
    private static readonly LinkedList<(string Key,SdvxSkin Skin)> cache=new();
    internal static SdvxSkin? Find(string key) {
        for (var node=cache.First;node is not null;node=node.Next) {
            if (node.Value.Key!=key) continue;
            cache.Remove(node); cache.AddFirst(node);
            return node.Value.Skin;
        }
        return null;
    }
    internal static void Remember(string key,SdvxSkin skin) {
        if (Find(key) is null) cache.AddFirst((key,skin));
        if (cache.Count>5) cache.RemoveLast();
    }
    internal SdvxSkin(Atlas atlas) {
        Notices=atlas.Notices ?? [];
        Layout=atlas.Layout ?? [];
        deckStyles=atlas.Deck_styles;
        deckBoxes=atlas.Deck_boxes;
        if (atlas.Deck_boxes is {} boxes) foreach (var (key,rect) in boxes) {
            if (key.Split('_') is not ["deck",string style,string slot] ||
                !int.TryParse(slot,out int lane) || (uint)lane>=8 ||
                rect is not [double x,double y,double w,double h]) continue;
            if (!deckParts.TryGetValue(style,out var group)) deckParts[style]=group=new DeckPart?[8];
            group[lane]=new(x,y,w,h,Enumerable.Range(0,23).Select(i=>key+"_"+i).ToArray());
        }
        using var input=new FileStream(atlas.Path,FileMode.Open,FileAccess.Read,FileShare.Read | FileShare.Delete);
        if (input.Length > 80*1024*1024) throw new InvalidDataException("预览帧格式无效");
        var decoded=new Dictionary<(int,int,int),Sprite>();
        foreach (var (name,dims) in atlas.Sprites) {
            // ChartSurface projects the original ribbon into each scanline.
            if (name.StartsWith("band_",StringComparison.Ordinal)) continue;
            if (dims is not [int offset,int w,int h] || w is <=0 or >4096 || h is <=0 or >4096 ||
                offset<0 || offset>input.Length-w*h*4L) continue;
            if (name!="lane_mask" && decoded.TryGetValue((offset,w,h),out var reused)) {
                images[name]=reused;
                continue;
            }
            var pixels=GC.AllocateUninitializedArray<uint>(w*h);
            input.Position=offset;
            input.ReadExactly(System.Runtime.InteropServices.MemoryMarshal.AsBytes(pixels.AsSpan()));
            // WinUI Image blends source-over. A neutral multiply mask on an
            // opaque field is a black overlay with A' = A - premultiplied grey.
            if (name=="lane_mask") {
                for (int i=0;i<pixels.Length;i++) {
                    uint v=pixels[i],grey=(((v>>16)&255)+((v>>8)&255)*2+(v&255)+2)>>2;
                    pixels[i]=((v>>24)-Math.Min(grey,v>>24))<<24;
                }
            }
            var sprite=new Sprite(w,h,pixels);
            if (name.StartsWith("notes_",StringComparison.Ordinal)) sprite.PreparePerspective();
            images[name]=sprite;
            if (name!="lane_mask") decoded[(offset,w,h)]=sprite;
        }
    }
}
