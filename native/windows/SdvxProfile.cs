using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media.Imaging;
using Windows.Globalization.NumberFormatting;
using static IIDXResourceViewer.I18n;

namespace IIDXResourceViewer;

internal sealed record ProfileChoice(int Id,string Title) {
    public string Label => string.IsNullOrWhiteSpace(Title) ? Id.ToString("D4") : Title;
}

internal sealed record SdvxProfile(bool Visible=true,bool Timer=true,int Seconds=600,
    bool ShowChallenge=true,string Challenge="none",bool ShowRetry=true,string Retry="none",string VividRetry="on",
    int Avatar=1,int Rank=0,bool ShowId=true,string Id="PLAYER",bool ShowVF=true,double VF=0)
{
    internal string RetryFor(int edition) => edition==5 ? VividRetry : Retry;
    internal string ChallengeFor(int edition) => edition==5 && Challenge=="best" ? "none" : Challenge;
}

internal sealed partial class ChartOptions
{
    private SdvxSkin.Atlas? profileChoices;
    private Action? refreshProfile;
    internal void SetProfile(SdvxSkin.Atlas? atlas) {
        if (profileChoices==atlas) return;
        profileChoices=atlas;
        refreshProfile?.Invoke();
    }

    private void PlayerSettings(SdvxCatalog catalog) {
        var updates=new List<Action>();
        bool refreshing=false;
        int Edition() => catalog.Theme(Value.Stage.Version)?.Id ?? 0;
        void Refresh() {
            refreshing=true;
            foreach (var update in updates) update();
            refreshing=false;
        }
        void Set(SdvxProfile next) {
            if (refreshing || syncing || Value.Profile==next) return;
            Value.Profile=next;
            Refresh();
            redraw(false);
        }
        StackPanel Section(string name) {
            var body=new StackPanel { Spacing=5,Visibility=Visibility.Collapsed };
            var button=Command(Tr(name),()=>body.Visibility=body.Visibility==Visibility.Visible ?
                Visibility.Collapsed : Visibility.Visible);
            button.HorizontalAlignment=HorizontalAlignment.Stretch;
            if (name=="曲目设置") updates.Add(()=>{
                button.Visibility=Value.Display.Track==0 ? Visibility.Visible : Visibility.Collapsed;
                if (Value.Display.Track!=0) body.Visibility=Visibility.Collapsed;
            });
            Children.Add(button); Children.Add(body);
            return body;
        }
        ToggleSwitch Gate(string name,Func<bool> get,Action<bool> set) {
            var flag=new ToggleSwitch { MinWidth=0,Height=30,FontSize=12,OnContent=name,OffContent=name };
            AutomationProperties.SetName(flag,name);
            updates.Add(()=>flag.IsOn=get());
            flag.Toggled+=(_,_)=>{ if (!refreshing && !syncing) set(flag.IsOn); };
            return flag;
        }
        var track=Section("曲目设置");
        var premium=Gate("PREMIUM TIME",()=>Value.Profile.Timer,on=>Set(Value.Profile with { Timer=on }));
        track.Children.Add(premium);
        NumberBox Clock(string label,int maximum) {
            var input=new NumberBox { Header=Tr(label),Width=104,Minimum=0,Maximum=maximum,SmallChange=1,
                SpinButtonPlacementMode=NumberBoxSpinButtonPlacementMode.Compact };
            input.ValueChanged+=(_,args)=>{
                if (!double.IsFinite(args.NewValue) || refreshing || syncing) return;
                int n=(int)Math.Round(args.NewValue),old=Value.Profile.Seconds;
                Set(Value.Profile with { Seconds=maximum==99 ? 60*n+old%60 : old/60*60+n });
            };
            return input;
        }
        var minutes=Clock("分钟",99);
        var seconds=Clock("秒",59);
        var clock=Row(minutes,seconds);
        track.Children.Add(clock);
        updates.Add(()=>{
            clock.Visibility=Value.Profile.Timer ? Visibility.Visible : Visibility.Collapsed;
            minutes.Value=Value.Profile.Seconds/60;
            seconds.Value=Value.Profile.Seconds%60;
        });
        void Option(bool retry) {
            var flag=Gate("",()=>retry ? Value.Profile.ShowRetry : Value.Profile.ShowChallenge,
                on=>Set(retry ? Value.Profile with { ShowRetry=on } : Value.Profile with { ShowChallenge=on }));
            var list=new ComboBox { Width=216,FontSize=12,Tag="data" };
            string[] keys=[];
            int edition=-1;
            updates.Add(()=>{
                if (edition!=Edition()) {
                    edition=Edition();
                    string label=retry ? edition>=7 ? "QUICK RETRY" : "AUTO QUICK RETRY" : "CHALLENGE";
                    flag.OnContent=flag.OffContent=label;
                    AutomationProperties.SetName(flag,label); AutomationProperties.SetName(list,label);
                    keys=edition==5 ? retry ? ["on","off"] : ["none","aaa","aaa_plus","s","uc","puc"] :
                        ["none","best","aaa","aaa_plus","s","uc","puc"];
                    list.ItemsSource=keys.Select(k=>k switch { "none"=>"—","aaa_plus"=>"AAA+",_=>k.ToUpperInvariant() }).ToArray();
                }
                list.SelectedIndex=Array.IndexOf(keys,retry ? Value.Profile.RetryFor(edition) : Value.Profile.ChallengeFor(edition));
                list.Visibility=flag.IsOn ? Visibility.Visible : Visibility.Collapsed;
            });
            list.SelectionChanged+=(_,_)=>{
                if (refreshing || syncing || list.SelectedIndex<0) return;
                string key=keys[list.SelectedIndex];
                Set(!retry ? Value.Profile with { Challenge=key } :
                    edition==5 ? Value.Profile with { VividRetry=key } : Value.Profile with { Retry=key });
            };
            track.Children.Add(flag); track.Children.Add(list);
        }
        Option(false); Option(true);

        var profile=Section("玩家资料");
        var master=Gate(Tr("玩家资料"),()=>Value.Profile.Visible,on=>Set(Value.Profile with { Visible=on }));
        var rows=new StackPanel { Spacing=4 };
        profile.Children.Add(master); profile.Children.Add(rows);
        updates.Add(()=>rows.Visibility=master.IsOn ? Visibility.Visible : Visibility.Collapsed);
        void Picker(bool avatar) {
            string label=Tr(avatar ? "头像" : "段位");
            int Current() => avatar ? Value.Profile.Avatar : Value.Profile.Rank;
            ProfileChoice[] Choices() => (avatar ? profileChoices?.Avatars : profileChoices?.Ranks) ?? [];
            void Pick(int id) => Set(avatar ? Value.Profile with { Avatar=id } : Value.Profile with { Rank=id });
            var flag=Gate(label,()=>Current()!=-1,on=>Pick(on ? Choices().FirstOrDefault()?.Id ?? (avatar ? 1 : 0) : -1));
            var search=new AutoSuggestBox { TextMemberPath="Label", DisplayMemberPath="Label", Tag="data", Width=216,
                PlaceholderText=label, FontSize=12 };
            AutomationProperties.SetName(search,label);
            // Keep the suggestion list bounded even for editions with thousands of avatars.
            IEnumerable<ProfileChoice> Filter(string text) => Choices().Where(x=>x.Label.Contains(text,StringComparison.OrdinalIgnoreCase));
            search.TextChanged+=(_,args)=>{
                if (args.Reason!=AutoSuggestionBoxTextChangeReason.UserInput) return;
                search.ItemsSource=Filter(search.Text.Trim()).Take(50).ToArray();
            };
            search.QuerySubmitted+=(_,args)=>{
                var text=args.QueryText.Trim();
                var entry=args.ChosenSuggestion as ProfileChoice ??
                    (int.TryParse(text,out int id) ? Choices().FirstOrDefault(x=>x.Id==id) : Filter(text).FirstOrDefault());
                if (entry is not null) Pick(entry.Id);
                Refresh();
            };
            var reroll=Command(Tr("重抽"),()=>{
                var values=Choices();
                if (values.Length==0) { Pick(-2); return; }
                int next=Random.Shared.Next(values.Length);
                if (values[next].Id==Current()) next=(next+1)%values.Length;
                Pick(values[next].Id);
            });
            updates.Add(()=>{
                search.Visibility=flag.IsOn ? Visibility.Visible : Visibility.Collapsed;
                reroll.IsEnabled=flag.IsOn;
                int id=Current()==-2 ? (avatar ? profileChoices?.Avatar : profileChoices?.Rank) ?? 0 : Current();
                if (search.FocusState==FocusState.Unfocused || id!=Current())
                    search.Text=Choices().FirstOrDefault(x=>x.Id==id)?.Label ?? (id<0 ? "" : id.ToString());
            });
            rows.Children.Add(Row(flag,reroll));
            rows.Children.Add(search);
        }
        Picker(true);
        var idFlag=Gate(Tr("玩家 ID"),()=>Value.Profile.ShowId,on=>Set(Value.Profile with { ShowId=on }));
        var player=new TextBox { Width=216,MaxLength=24,Tag="data" };
        AutomationProperties.SetName(player,Tr("玩家 ID"));
        void CommitId() => Set(Value.Profile with { Id=player.Text.Trim() });
        player.LostFocus+=(_,_)=>CommitId();
        player.KeyDown+=(_,e)=>{ if (e.Key==Windows.System.VirtualKey.Enter) { CommitId(); e.Handled=true; } };
        var newId=Command(Tr("重抽"),()=>Set(Value.Profile with { Id=$"P{Random.Shared.Next(10000000):D7}" }));
        rows.Children.Add(Row(idFlag,newId)); rows.Children.Add(player);
        Picker(false);
        var vfFlag=Gate("VF",()=>Value.Profile.ShowVF,on=>Set(Value.Profile with { ShowVF=on }));
        var vf=new NumberBox { Width=216,Minimum=0,Maximum=99.999,SmallChange=.001,
            NumberFormatter=new DecimalFormatter { IntegerDigits=1,FractionDigits=3,IsGrouped=false },
            SpinButtonPlacementMode=NumberBoxSpinButtonPlacementMode.Compact };
        AutomationProperties.SetName(vf,"VF");
        vf.ValueChanged+=(_,e)=>{ if (double.IsFinite(e.NewValue)) Set(Value.Profile with { VF=Math.Round(e.NewValue,3) }); };
        rows.Children.Add(vfFlag); rows.Children.Add(vf);
        updates.Add(()=>{
            newId.IsEnabled=Value.Profile.ShowId;
            player.Visibility=Value.Profile.ShowId ? Visibility.Visible : Visibility.Collapsed;
            if (player.FocusState==FocusState.Unfocused) player.Text=Value.Profile.Id;
            vf.Visibility=Value.Profile.ShowVF ? Visibility.Visible : Visibility.Collapsed;
            vf.Value=Value.Profile.VF;
        });
        refreshProfile=Refresh;
        paletteUpdates.Add(Refresh);
        Refresh();
    }
}

internal sealed partial class SdvxStage
{
    private sealed record ProfileKey(string Audio,int Version,int Avatar,int Rank,string PlayerId,double VF,string Challenge,string Retry);
    private readonly Canvas profileLayer=new() { IsHitTestVisible=false };
    private readonly Dictionary<string,Image> profileArt=[];
    private readonly Dictionary<char,WriteableBitmap> timerArt=[];
    private readonly Image[] timerDigits=Digits();
    private readonly SemaphoreSlim profileGate=new(1,1);
    private int profileRevision,lastSecond=-1;
    private ProfileKey? profileKey;
    internal SdvxSkin.Atlas? ProfileAtlas { get; private set; }

    private void ClearProfile() {
        profileRevision++; profileKey=null; ProfileAtlas=null;
        profileLayer.Children.Clear(); profileArt.Clear(); timerArt.Clear();
        foreach (var digit in timerDigits) digit.Source=null;
        lastSecond=-1;
    }

    internal async void ConfigureProfile(SdvxCatalog data,SdvxTheme? next,SdvxProfile value,Backend? core) {
        if (next is null || core is null) { ClearProfile(); return; }
        var key=new ProfileKey(data.Audio,next.Id,value.Avatar,value.Rank,value.ShowId ? value.Id : "",
            value.ShowVF ? value.VF : -1,value.ChallengeFor(next.Id),value.RetryFor(next.Id));
        if (key==profileKey) return;
        if (profileKey?.Version!=key.Version) ClearProfile();
        profileKey=key;
        int revision=++profileRevision;
        try {
            await Task.Delay(105);
            if (revision!=profileRevision) return;
            await profileGate.WaitAsync();
            SdvxSkin.Atlas atlas;
            SdvxSkin raw;
            try {
                if (revision!=profileRevision) return;
                atlas=await core.Request<SdvxSkin.Atlas>("sdvx_profile",new() {
                    ["audio"]=data.Audio,["version"]=next.Id,["avatar"]=key.Avatar,["rank"]=key.Rank,
                    ["player_id"]=key.PlayerId,["vf"]=key.VF,["challenge"]=key.Challenge,["retry"]=key.Retry
                });
                if (revision!=profileRevision || atlas.Layout is null) return;
                raw=await Task.Run(()=>new SdvxSkin(atlas));
            } finally { profileGate.Release(); }
            if (revision!=profileRevision) return;
            ProfileAtlas=atlas;
            profileLayer.Children.Clear(); profileArt.Clear(); timerArt.Clear();
            lastSecond=-1;
            profileLayer.RenderTransform=hudScale;
            foreach (string name in new[]{"timer","challenge","retry","profile"}) {
                if (raw[name] is not {} sprite || atlas.Layout.GetValueOrDefault(name) is not [double x,double y,double w,double h]) continue;
                var image=Layer(); image.Source=sprite.Image();
                Place(image,x,y,w,h);
                profileLayer.Children.Add(image); profileArt[name]=image;
            }
            if (atlas.Layout.GetValueOrDefault("timer_digits") is [double left,double top,double width,double height]) {
                foreach (char ch in "0123456789:") {
                    if (raw[ch==':' ? "timer_colon" : "timer_"+ch] is {} glyph) timerArt[ch]=glyph.Image();
                }
                for (int i=0;i<5;i++) {
                    Place(timerDigits[i],left+i*width/5,top,width/5,height);
                    profileLayer.Children.Add(timerDigits[i]);
                }
            }
            changed();
        } catch (Exception error) {
            if (revision==profileRevision) Report(Tr(error.Message));
        }
    }

    private void DrawProfile(ChartTuning tuning,double time) {
        if (ProfileAtlas is null) return;
        var profile=tuning.Profile;
        bool premium=tuning.Display.Track==0;
        void ShowField(string name,bool show) {
            if (!profileArt.TryGetValue(name,out var field)) return;
            var visibility=show ? Visibility.Visible : Visibility.Collapsed;
            if (field.Visibility!=visibility) field.Visibility=visibility;
        }
        ShowField("profile",profile.Visible);
        ShowField("challenge",premium && profile.ShowChallenge);
        ShowField("retry",premium && profile.ShowRetry);
        bool clock=premium && profile.Timer;
        ShowField("timer",clock);
        int remaining=clock ? Math.Clamp(profile.Seconds-(int)time,0,5999) : -1;
        if (remaining==lastSecond) return;
        lastSecond=remaining;
        string text=clock ? $"{remaining/60:D2}:{remaining%60:D2}" : "";
        for (int i=0;i<5;i++) timerDigits[i].Source=clock ? timerArt.GetValueOrDefault(text[i]) : null;
    }
}
