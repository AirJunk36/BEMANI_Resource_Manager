using Microsoft.UI.Xaml.Media.Imaging;
using System.Runtime.InteropServices.WindowsRuntime;

namespace IIDXResourceViewer;

internal sealed record SdvxTheme(int Id,string Key,bool Has_controller,bool Lane_only);
internal sealed record DeckCue(double Time,string Name);
internal sealed record SdvxCatalog(string Audio,string Chart,string Background,string Default_deck,
    string[] Actors,string[] Backgrounds,string[] Models,string[] Decks,string Deck_dir,DeckCue[] Deck_events,
    SdvxTheme[] Themes,string Title) {
    internal SdvxTheme? Theme(int version) => Themes.FirstOrDefault(v=>v.Id==version) ?? Themes.FirstOrDefault();
}

internal sealed class SdvxSkin
{
    internal sealed record Notice(int Side,int Loop,int Out,double Fps,string[] Frames)
    {
        internal string? At(double[] starts,double time,int leadMS,out double opacity) {
            opacity=0;
            if (leadMS<0 || Fps<=0 || Loop<0 || Out<=Loop || Out>Frames.Length) return null;
            double tail=(Frames.Length-Out)/Fps;
            int next=ChartTrack.LowerBound(starts,time-tail);
            if (next<starts.Length && starts[next]<=time-tail) next++;
            if (next==starts.Length) return null;
            double left=starts[next]-time,authored=Out/Fps,lead=leadMS==0 ? authored : leadMS/1000d;
            if (left>lead || left<=-tail) return null;
            double t=Math.Clamp(Math.Min(left+tail,lead-left)/Math.Min(.11,lead*.4),0,1);
            opacity=t*t*(3-2*t);
            int i;
            if (left<=0) i=Out+(int)(-left*Fps);
            else {
                i=(int)((lead-left)*Fps*Math.Max(1,authored/lead));
                if (i>=Out) i=Loop+(i-Loop)%(Out-Loop);
            }
            return (uint)i<Frames.Length ? Frames[i] : null;
        }
    }
    internal sealed record Atlas(string Key,string Path,Dictionary<string,int[]> Sprites,string[] Warnings,Notice[]? Notices=null,
        Dictionary<string,double[]>? Layout=null,int Version=0,double Ready_seconds=0,
        double End_seconds=0,Dictionary<string,double>? End_durations=null,
        Dictionary<string,double[]>? Deck_boxes=null,Dictionary<string,string>? Deck_styles=null,
        ProfileChoice[]? Avatars=null,ProfileChoice[]? Ranks=null,int Avatar=1,int Rank=0);
    internal sealed record DeckPart(double X,double Y,double W,double H,string[] Frames);
    private readonly Dictionary<string,DeckPart?[]> deckParts=[];
    private readonly Dictionary<string,string>? deckStyles;
    private readonly Dictionary<string,double[]>? deckBoxes;
    internal (double Scale,double Top) DeckTransform(string name) =>
        deckBoxes?.GetValueOrDefault(name) is [double scale,double top,_,_] && scale>0 ? (scale,top) : (1,0);
    internal DeckPart?[]? Deck(string name) =>
        deckParts.GetValueOrDefault(deckStyles?.GetValueOrDefault(name) ?? "v") ?? deckParts.GetValueOrDefault("v");
    internal readonly Notice[] Notices;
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
        if (cache.Count>4) cache.RemoveLast();
    }
    internal SdvxSkin(Atlas atlas) {
        Notices=atlas.Notices ?? [];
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
        foreach (var (name,dims) in atlas.Sprites) {
            // ChartSurface projects the original ribbon into each scanline.
            if (name.StartsWith("band_",StringComparison.Ordinal)) continue;
            if (dims is not [int offset,int w,int h] || w is <=0 or >4096 || h is <=0 or >4096 ||
                offset<0 || offset>input.Length-w*h*4L) continue;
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
        }
    }
}
