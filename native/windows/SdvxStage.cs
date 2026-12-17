using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;
using Microsoft.UI.Xaml.Media.Imaging;
using static IIDXResourceViewer.I18n;

namespace IIDXResourceViewer;

internal sealed record StageSelection(bool Background=true,bool Live2D=true,bool Nemsys=true,
    string Scene="",string Actor="",string Deck="",int Version=0)
{
    internal StageSelection Validate(SdvxCatalog? data) => this with {
        Scene=data?.Backgrounds.Contains(Scene)==true ? Scene : "",
        Actor=data?.Models.Contains(Actor)==true ? Actor : "",
        Deck=data?.Decks.Contains(Deck)==true ? Deck : "",
        Version=data?.Theme(Version)?.Id==Version ? Version : 0
    };
}

internal sealed record StageInfo(bool Still,bool Background,int Models,string[] Warnings);

// The UI assets, controller and animated scene have separate lifetimes.
// A skin selection must never rebuild the audio player or background.
internal sealed partial class SdvxStage(string? home, Action changed, Action redrawIntro) : IDisposable
{
    private static Image Layer() => new() { Stretch=Stretch.Fill, IsHitTestVisible=false };
    internal readonly Image Picture=Layer(), Foreground=Layer();
    private readonly Image judgement=Layer();
    internal readonly Canvas Overlay=new() { IsHitTestVisible=false };
    internal readonly Canvas Controller=new() { IsHitTestVisible=false };
    private readonly CompositeTransform laneCamera=new(),impactCamera=new(),deckCamera=new();
    private readonly Image monitor=Layer(), logo=Layer(), console=Layer(), title=Layer(), progress=Layer();
    private readonly TextBlock track=new() { Foreground=new SolidColorBrush(Microsoft.UI.Colors.White), MaxLines=1,TextTrimming=TextTrimming.CharacterEllipsis };
    internal readonly TextBlock Status=new() { FontSize=12, VerticalAlignment=VerticalAlignment.Center,
        Visibility=Visibility.Collapsed,Margin=new(0,0,4,0) };
    internal bool HasDeck { get; private set; }
    internal bool HasArt { get; private set; }
    internal SdvxSkin? Skin { get; private set; }
    private SdvxSkin? turnEffects;
    private readonly RawFrameReader frames=new(), frontFrames=new();
    private Backend? worker;
    private SdvxCatalog? catalog;
    private SdvxTheme? theme;
    private StageSelection? selection;
    private string? deckName;
    private string scene="", actor="";
    private int revision,skinToken;
    private double wanted,actorScale=1,actorOffset,barWidth;
    private int lastTick=-1;
    private bool visuals, busy, still, loadingSkin;

    private void Report(string text,bool working=false) {
        Status.Text=working ? "…" : "⚠";
        Status.Visibility=text.Length==0 ? Visibility.Collapsed : Visibility.Visible;
        ToolTipService.SetToolTip(Status,text);
        Microsoft.UI.Xaml.Automation.AutomationProperties.SetName(Status,text);
    }

    private async Task LoadSkin(SdvxTheme? next,Backend? core) {
        if (next?.Key==theme?.Key) return;
        int token=++skinToken;
        theme=next; turnEffects=null;
        if (next is null || catalog is null || core is null) { Install(null); return; }
        if (SdvxSkin.Find(next.Key) is {} cached) {
            Install(cached);
            await LoadTurns(next,core,token);
            return;
        }
        loadingSkin=true;
        try {
            if (Skin is not null) await Task.Delay(36);
            if (token!=skinToken) return;
            var atlas=await core.Request<SdvxSkin.Atlas>("sdvx_skin",new() { ["audio"]=catalog.Audio, ["version"]=next.Id });
            if (token!=skinToken) return;
            var fresh=await Task.Run(()=>new SdvxSkin(atlas));
            if (token!=skinToken) return;
            SdvxSkin.Remember(atlas.Key,fresh);
            Install(fresh);
            await LoadTurns(next,core,token);
            if (token!=skinToken) return;
            if (atlas.Warnings.Length!=0) Report(string.Join("\n",atlas.Warnings.Select(w=>Tr(w))));
        } catch (Exception ex) {
            if (token==skinToken) { Install(null); Report(Tr(ex.Message)); }
        }
    }

    private async Task LoadTurns(SdvxTheme next,Backend core,int token) {
        if (next.Turn_key is not { Length:>0 } key) return;
        if (SdvxSkin.Find(key) is {} cached) { turnEffects=cached; return; }
        try {
            await Task.Delay(110);
            if (token!=skinToken || catalog is null) return;
            var atlas=await core.Request<SdvxSkin.Atlas>("sdvx_skin",
                new() { ["audio"]=catalog.Audio, ["version"]=next.Id, ["turns"]=true });
            if (token!=skinToken || atlas.Key!=key || atlas.Sprites.Count==0) return;
            var effects=await Task.Run(()=>new SdvxSkin(atlas));
            if (token!=skinToken) return;
            SdvxSkin.Remember(key,effects);
            turnEffects=effects;
            changed();
        } catch (Exception) { /* Optional archive. Keep the standard rail effect. */ }
    }

    private void Install(SdvxSkin? value) {
        Skin=value;
        loadingSkin=false;
        monitor.Source=value?["gamehud_top"]?.Image();
        logo.Source=value?["gamehud_top_logo"]?.Image();
        InstallField(value);
        title.Source=value?["hud_info_base"]?.Image();
        progress.Source=value?["hud_time_bar"]?.Image();
        track.Text=title.Source is null ? "" : catalog?.Title ?? "";
        if (deckName=="@version") deckName=null;
        UpdateDeck();
        changed();
    }

    private void UpdateDeck() {
        if (catalog is null || selection is null) return;
        bool automatic=selection.Deck=="";
        string? command=automatic && visuals ? catalog.Deck_events.LastOrDefault(e=>e.Time<=wanted)?.Name : null;
        string name=command ?? (automatic ? catalog.Default_deck : selection.Deck);
        if (automatic && command is null && theme is {Id:4,Has_controller:false} && catalog.Decks.Contains("nemsys_0011"))
            name="nemsys_0011";
        if (!selection.Nemsys) name="";
        else if (automatic && command is null && theme?.Has_controller==true && (name=="" || name=="nemsys_0000")
            && (loadingSkin || Skin?["controller"] is not null)) name="@version";
        if (name==deckName) return;
        deckLoad=Task.CompletedTask;
        deckName=name;
        HasDeck=name!="";
        if (name=="@version") {
            console.Source=null;
            var deck=Skin?["controller"];
            if (deck is not null) console.Source=deck.Image();
        } else if (name!="" && catalog.Decks.Contains(name)) {
            var file=new BitmapImage { DecodePixelWidth=1350,DecodePixelType=DecodePixelType.Physical };
            file.ImageFailed+=(_,_)=>{
                if (console.Source==file) { HasDeck=false; console.Source=null; changed(); }
            };
            console.Source=file;
            string path=Path.Combine(catalog.Deck_dir,name+".png");
            if (Offline) deckLoad=OpenDeck(file,path);
            else file.UriSource=new Uri(path);
        } else console.Source=null;
    }

    internal async void Configure(SdvxCatalog? data,ChartTuning tuning,Backend? skinCore) {
        if (data is null) return;
        bool same=catalog?.Chart==data.Chart;
        catalog=data; selection=tuning.Stage;
        track.Text=title.Source is null ? "" : data.Title;
        if (visuals!=tuning.ChartVisuals || actorScale!=tuning.ActorSize/100 || actorOffset!=tuning.ActorOffset/100) lastTick=-1;
        visuals=tuning.ChartVisuals;
        actorScale=tuning.ActorSize/100; actorOffset=tuning.ActorOffset/100;
        var next=data.Theme(selection.Version);
        skinLoad=LoadSkin(next,skinCore);
        ConfigureHud(data,next,tuning.Display,skinCore);
        profileLoad=ConfigureProfile(data,next,tuning.Profile,skinCore);
        UpdateDeck();
        string bg=selection.Background ? (selection.Scene=="" ? data.Background : selection.Scene) : "";
        string model=selection.Live2D ? (selection.Actor=="" && data.Actors.Length>0 ? "auto" : selection.Actor) : "";
        if (same && bg==scene && model==actor) return;
        StopArt();
        scene=bg; actor=model;
        if (home is null || (bg=="" && model=="")) { changed(); return; }
        int version=revision;
        busy=true;
        Report(Tr("正在加载场景…"),true);
        changed();
        try {
            await Task.Delay(48);
            if (version!=revision) return;
            var backend=await Task.Run(()=>new Backend(home,background:true));
            if (version!=revision) { backend.Dispose(); return; }
            worker=backend;
            var info=await backend.Request<StageInfo>("sdvx_stage_open",new() {
                ["audio"]=data.Audio, ["chart"]=data.Chart, ["background"]=bg, ["model"]=model,
                ["width"]=432, ["renderer"]="gpu", ["visuals"]=visuals
            });
            if (version!=revision) return;
            still=info.Still;
            HasArt=info.Background || info.Models>0;
            await Render(backend,version);
            if (version!=revision) return;
            Report(string.Join("\n",info.Warnings.Select(s=>Tr(s))));
            changed();
        } catch (Exception error) { Failed(version,error); }
    }

    internal void Update(double seconds,double duration,ChartTuning tuning) {
        wanted=seconds;
        if (barWidth>0 && progress.Source is not null)
            progressClip.Rect=new(0,0,duration>0 ? barWidth*Math.Clamp(seconds/duration,0,1) : 0,progress.Height);
        if (tuning.ChartVisuals!=visuals || tuning.ActorSize/100!=actorScale || tuning.ActorOffset/100!=actorOffset) {
            visuals=tuning.ChartVisuals; actorScale=tuning.ActorSize/100; actorOffset=tuning.ActorOffset/100; lastTick=-1;
        }
        if (catalog?.Deck_events.Length>0) {
            var previous=deckName;
            UpdateDeck();
            if (deckName!=previous) changed();
        }
        if (!busy && !still && worker is not null && lastTick!=(int)(seconds*60)) Advance(worker,revision);
    }

    private async void Advance(Backend backend,int version) {
        try { await Render(backend,version); }
        catch (Exception error) { Failed(version,error); }
    }

    private async Task Render(Backend backend,int version) {
        busy=true;
        bool initial=Picture.Source is null;
        do {
            double at=wanted, scale=actorScale, offset=actorOffset;
            bool effects=visuals;
            lastTick=(int)(at*60);
            var reply=await backend.Request<PreviewReply>("sdvx_stage_frame",new() { ["seconds"]=at, ["visuals"]=effects, ["actor_scale"]=scale, ["actor_offset"]=offset });
            if (version!=revision) return;
            if (!still && (effects!=visuals || scale!=actorScale || offset!=actorOffset || Math.Abs(at-wanted)>.25)) continue;
            if (reply.Kind=="raw") SetArt(reply);
            if (initial) break;
        } while (!still && lastTick!=(int)(wanted*60));
        busy=false;
    }

    private void SetArt(PreviewReply art) {
        var image=frames.Read(art);
        if (Picture.Source!=image) Picture.Source=image;
        var front=art.Foreground is {} layer ? frontFrames.Read(layer) : null;
        if (Foreground.Source!=front) Foreground.Source=front;
    }

    private void Failed(int version,Exception error) {
        if (version!=revision) return;
        worker?.Dispose(); worker=null;
        busy=false;
        if (Picture.Source is null) HasArt=false;
        Report(Tr("场景加载失败")+"\n"+Tr(error.Message));
        changed();
    }

    private void StopArt() {
        revision++;
        worker?.Dispose(); worker=null;
        frames.Dispose(); Picture.Source=null;
        frontFrames.Dispose(); Foreground.Source=null;
        lastTick=-1;
        HasArt=busy=still=false;
        Report("");
    }

    internal void Clear() {
        StopArt(); ClearRun(); ClearHud(); ClearProfile(); skinToken++;
        selection=null; catalog=null; theme=null;
        deckName=null; scene=actor="";
        wanted=0; loadingSkin=HasDeck=false;
        Skin=turnEffects=null;
        InstallField(null);
        monitor.Source=logo.Source=console.Source=title.Source=progress.Source=null;
        track.Text="";
    }

    public void Dispose() => Clear();
}
