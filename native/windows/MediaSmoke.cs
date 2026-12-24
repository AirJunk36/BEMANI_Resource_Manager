using System.Diagnostics;
using System.Text.Json;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Automation;
using Microsoft.UI.Xaml.Media;
using Microsoft.UI.Xaml.Media.Imaging;
using Windows.Storage.Streams;

namespace IIDXResourceViewer;

public sealed partial class MainWindow
{
    private static FrameworkElement? FindTestControl(DependencyObject node, string name) {
        if (node is FrameworkElement element && (element.Name == name || AutomationProperties.GetAutomationId(element) == name)) return element;
        for (int i=0; i<VisualTreeHelper.GetChildrenCount(node); ++i)
            if (FindTestControl(VisualTreeHelper.GetChild(node, i), name) is {} match) return match;
        return null;
    }

    private async Task CheckProfileDraft(ChartTimeline timeline)
    {
        var catalog = new SdvxCatalog("", "", "", "", [], [], [], [], "", [], [new(7,"ver07",true,false)], "");
        var tuning = new ChartTuning("sdvx");
        var options = new ChartOptions(timeline with { Stage = catalog }, tuning, 180, _ => {});
        var panel = new ScrollViewer { Content=options };
        SongPreviewHost.Children.Add(panel);
        try {
            var profile = options.Children.OfType<StackPanel>().Single(x => x.Name=="PlayerSettings");
            profile.Visibility = Visibility.Visible;
            await AwaitState(() => profile.ActualHeight > 0, "SDVX player settings");
            var style = (ComboBox)FindTestControl(profile, "chart.profile.style")!;
            style.SelectedIndex = 1;
            var vf = (TextBox)FindTestControl(profile, "chart.vf")!;
            var axis = (TextBox)FindTestControl(profile, "chart.radar.2")!;
            await AwaitState(() => axis.ActualHeight > 0 && vf.ActualHeight > 0, "editable radar and VF");
            async Task Edit(TextBox field, string draft, string end) {
                if (!field.Focus(FocusState.Programmatic)) throw new Exception("Cannot focus player card field");
                field.Text = draft;
                field.SelectionStart = draft.Length;
                foreach (int bpm in new[] { 135, 280, 666 }) {
                    options.SetTempo(bpm);
                    options.SetProfile(new SdvxSkin.Atlas("test","",new(),[],Version:7,Chart_radar:[42,35,bpm,70,20,58]));
                    await Task.Delay(40);
                    if (field.Text!=draft || field.SelectionStart!=draft.Length || field.FocusState==FocusState.Unfocused)
                        throw new Exception("Profile update interrupted " + draft);
                }
                field.Text=draft+end;
            }
            await Edit(vf,"17.","021");
            await Edit(axis,"148.","57");
            if (!style.Focus(FocusState.Programmatic)) throw new Exception("Cannot leave radar field");
            options.SetProfile(null);
            await AwaitState(() => axis.FocusState==FocusState.Unfocused && tuning.Profile.VF==17.021
                && tuning.Profile.RadarAt(2)==148.57, "player card changes commit on blur", 5);
        } finally { SongPreviewHost.Children.Remove(panel); }
    }

    private async Task CheckIidxDock(SongStudioPane pane,string testRoot) {
        var chart=pane.ChartView!;
        var scroll=pane.SettingsScroll;
        var media=pane.Player.Source;
        var timeline=chart.Timeline;
        await AwaitState(()=>chart.Options is { ActualHeight:>0 } && scroll.ScrollableHeight>0,
            "IIDX settings below preview");
        var options=chart.Options!;
        Windows.Foundation.Rect Bounds(FrameworkElement view) => view.TransformToVisual(pane)
            .TransformBounds(new(0,0,view.ActualWidth,view.ActualHeight));
        void CheckBounds() {
            if (chart.SidebarVisible || !ReferenceEquals(options,chart.Options) ||
                Bounds(chart).Bottom>Bounds(scroll).Top || Bounds(scroll).Bottom>Bounds(pane.CommandsPanel).Top ||
                Bounds(options).Top<Bounds(chart).Bottom || scroll.ActualHeight<=0)
                throw new Exception("IIDX settings overlap preview or controls");
        }
        CheckBounds();
        async Task CaptureDock(string name) {
            string path=Path.Combine(testRoot,name);
            File.WriteAllBytes(path,[]);
            await CapturePreview(path,pane);
        }
        await CaptureDock("iidx-dock.png");
        double oldWidth=pane.MaxWidth,oldHeight=pane.MaxHeight;
        try {
            pane.MaxWidth=350; pane.MaxHeight=350;
            Root.UpdateLayout();
            SmokeTrace($"IIDX small pane {pane.ActualWidth}, settings {scroll.ActualWidth}, extent {scroll.ExtentWidth}, scroll {scroll.ScrollableWidth}");
            await CaptureDock("iidx-compact.png");
            await AwaitState(()=>scroll.ActualWidth<=351 &&
                Bounds(options).Right<=Bounds(scroll).Right+scroll.ScrollableWidth+.5,"compact IIDX settings",5);
            CheckBounds();
            double before=chart.ActualHeight;
            chart.CloseSettings();
            await AwaitState(()=>scroll.Visibility==Visibility.Collapsed && chart.ActualHeight>before,
                "IIDX settings fold");
            chart.ShowSettings();
            await AwaitState(()=>chart.Options is { ActualHeight:>0 } && scroll.Visibility==Visibility.Visible,
                "IIDX settings reopen");
        } finally { pane.MaxWidth=oldWidth; pane.MaxHeight=oldHeight; Root.UpdateLayout(); }
        if (!ReferenceEquals(media,pane.Player.Source) || !ReferenceEquals(timeline,chart.Timeline))
            throw new Exception("IIDX settings reloaded song or chart");
    }

    private async Task CheckIidxFolder(string testRoot, string songIfs, SongStudioPane pane)
    {
        var data=Directory.GetParent(songIfs)?.Parent;
        if (data is null) return;
        string bms=Path.Combine(data.Parent?.Parent?.FullName ?? data.FullName,"BMS","5.1.1(ReMix)");
        if (Directory.Exists(bms)) {
            using var worker=new Backend(home,background:true);
            var source=await ReadBmsFolder(worker,bms,"");
            if (source.Title!="5.1.1(ReMix)" || source.Charts.Count!=21 || source.Charts.Count(c=>c.Included)!=9)
                throw new Exception($"BMS folder contents: {source.Title}, {source.Charts.Count}");
            SmokeTrace("BMS folder: 21 variants and 9 slots");
        }
        bool hasSkin=new[]{"graphic","ifs"}.Any(name=>File.Exists(Path.Combine(data.FullName,name,"gmframe0.ifs")));
        if (!hasSkin) return;
        var media=pane.Player.Source;
        pane.ChartPreview.IsChecked=true;
        try {
            await AwaitState(()=>!pane.IsBusy && pane.ChartView?.Timeline?.Iidx!=null,"IIDX chart metadata");
            var chart=pane.ChartView!;
            await chart.IidxLoad;
            if (!chart.IidxReady || chart.Timeline!.Iidx!.Themes[0].Version!=22)
                throw new Exception("IIDX 22 frame unavailable");
            await CheckIidxDock(pane,testRoot);
            await AwaitState(()=>chart.Options?.IidxSwitch is not null,"IIDX game UI selector");
            var options=chart.Options!;
            options.IidxSwitch!.IsChecked=false;
            if (chart.IidxReady) throw new Exception("IIDX frame remained visible when disabled");
            options.IidxSwitch.IsChecked=true;
            await chart.IidxLoad;
            options.SideChoice.SelectedItem="2P";
            if (!chart.IidxReady || chart.Tuning.Side!="2P" || !ReferenceEquals(media,pane.Player.Source))
                throw new Exception("Switching IIDX side or frame changed the song");
            if (chart.Timeline!.Iidx!.Themes[0].Graph) {
                options.GraphSwitch!.IsChecked=true;
                await chart.IidxLoad;
                if (chart.Timeline!.Iidx!.HasGraphTag) {
                    var best=(NumberBox)FindTestControl(options,"chart.graph.best")!;
                    var target=(ComboBox)FindTestControl(options,"chart.graph.target")!;
                    var custom=(NumberBox)FindTestControl(options,"chart.graph.custom")!;
                    best.Value=900;
                    void Choose(string name) => target.SelectedIndex=Array.IndexOf(IidxTarget.Extended,name);
                    Choose("%");
                    if (custom.Value!=85 || chart.Tuning.Goal2.Caption(2000)!="DJ 85%")
                        throw new Exception("IIDX percentage default");
                    custom.Value=85.5;
                    Choose("rival_average"); custom.Value=712;
                    Choose("ghost"); custom.Value=890;
                    Choose("rival_average");
                    if (custom.Value!=712 || chart.Tuning.Goal1!=new IidxTarget("EX",900))
                        throw new Exception("IIDX independent reference EX scores");
                    Choose("jiko");
                    if (chart.Tuning.Goal2.ShowThird || chart.Tuning.Goal2.Score(2000,chart.Tuning.Goal1.Score(2000))!=900)
                        throw new Exception("IIDX personal best comparison");
                    Choose("%");
                    if (chart.Tuning.Goal2.Custom!=855 || custom.Value!=85.5)
                        throw new Exception("IIDX percentage precision");
                    Choose("AAA"); best.Value=0;
                }
                var position=options.GraphPosition!;
                if (position.Parent is not FrameworkElement { Visibility:Visibility.Visible } ||
                    chart.IidxMovie?.Parent is not Canvas { RenderTransform:TranslateTransform center })
                    throw new Exception("IIDX SP graph motion missing");
                position.SelectedIndex=1;
                await AwaitState(()=>center.X<0,"IIDX 22 inner graph");
                position.SelectedIndex=0;
                await AwaitState(()=>Math.Abs(center.X)<.01,"IIDX 22 outer graph");
                if (!ReferenceEquals(media,pane.Player.Source))
                    throw new Exception("IIDX graph position changed the song");
                options.GraphSwitch.IsChecked=false;
                await chart.IidxLoad;
            }
            chart.CloseSettings();
            pane.Player.PlaybackSession.Position=TimeSpan.FromSeconds(52.82);
            await AwaitState(()=>Math.Abs(chart.Position-52.82)<.1,"IIDX frame seek");
            string shot=Path.Combine(testRoot,"chart-iidx-frame.png");
            File.WriteAllBytes(shot,[]);
            await Task.Delay(220);
            await CapturePreview(shot,chart);

            var dp=pane.ChartChoice.Items.OfType<SongChart>().First(c=>c.Id>=5);
            pane.ChartChoice.SelectedItem=dp;
            await AwaitState(()=>!pane.IsBusy && pane.ChartView?.Timeline?.Layout=="dp","IIDX 22 DP selection",45);
            chart=pane.ChartView!;
            await chart.IidxLoad;
            if (chart.IidxMovieCount!=4) throw new Exception("IIDX DP needs four BGA windows");
            if (chart.Timeline!.Iidx!.Themes[0].Graph) {
                chart.ShowSettings();
                await AwaitState(()=>chart.Options?.GraphSwitch is not null,"IIDX DP graph settings");
                var toggle=chart.Options!.GraphSwitch!;
                var dpMedia=pane.Player.Source;
                toggle.IsChecked=true;
                await chart.IidxLoad;
                if (chart.IidxMovieCount!=2 || !ReferenceEquals(dpMedia,pane.Player.Source))
                    throw new Exception("IIDX DP graph interrupted the two remaining windows");
                var position=chart.Options!.GraphPosition!;
                position.SelectedIndex=1;
                if (chart.IidxMovieCount!=2 || chart.IidxMovie is null || Canvas.GetLeft(chart.IidxMovie)<960 ||
                    !chart.Tuning.Snapshot().IidxGraphInside || !ReferenceEquals(dpMedia,pane.Player.Source))
                    throw new Exception("IIDX DP left graph did not move BGA to the right");
                position.SelectedIndex=0;
                if (chart.IidxMovie is null || Canvas.GetLeft(chart.IidxMovie)>960)
                    throw new Exception("IIDX DP right graph did not move BGA to the left");
                toggle.IsChecked=false;
                await chart.IidxLoad;
                if (chart.IidxMovieCount!=4 || !ReferenceEquals(dpMedia,pane.Player.Source))
                    throw new Exception("IIDX DP graph did not restore both right windows");
                chart.CloseSettings();
            }
        } finally { pane.ChartPreview.IsChecked=false; }
        if (pane.SettingsScroll.Visibility!=Visibility.Visible || pane.ChartView is not null)
            throw new Exception("Song settings did not return on chart close");
    }

    private async Task CheckSongDetails(string testRoot, string game)
    {
        if (contents.Count < 2 || contents[0].Type != "song" || contents[1].Type != "songDetails")
            throw new Exception(game + " song details not below full song preview");
        ContentsList.SelectedItem = contents[1];
        await AwaitState(() => previewKind == "songDetails" &&
            FindTestControl(SongPreviewHost, "ChartSheet") is Image { ActualHeight: > 0, Source: BitmapImage { PixelWidth: 1344 } },
            game + " chart sheet");
        if (MainPlaybackControls.Visibility != Visibility.Collapsed || songPreviewPane != null)
            throw new Exception("Player active over chart sheet");
        var data = await Request<SongDetails>("song_details");
        var sheet = (Image)FindTestControl(SongPreviewHost, "ChartSheet")!;
        var choice = (ComboBox)FindTestControl(SongPreviewHost, "SongDifficulty")!;
        var pages = (ComboBox)FindTestControl(SongPreviewHost, "SheetPage")!;
        if (data.Game != game || choice.Items.Count != data.Charts.Length || data.Charts.Length == 0)
            throw new Exception(game + " missing difficulties");
        string shot = Path.Combine(testRoot, game + "-details.png");
        File.WriteAllBytes(shot, []);
        await CapturePreview(shot);
        async Task Change(ComboBox list, int index) {
            var previous = sheet.Source;
            list.SelectedIndex = index;
            await AwaitState(() => sheet.Source is BitmapImage { PixelWidth: 1344 } &&
                !ReferenceEquals(previous, sheet.Source), game + " updated " + list.Name);
        }
        if (pages.Items.Count > 1) await Change(pages, pages.Items.Count - 1);
        if (choice.Items.Count > 1) await Change(choice, (choice.SelectedIndex + 1) % choice.Items.Count);
        var chart = data.Charts[choice.SelectedIndex];
        if (pages.SelectedIndex != 0 || pages.Items.Count != chart.Pages)
            throw new Exception("Chart page did not reset");
        var file = await Request<ExportReply>("export_song_sheet", new() {
            ["chart"] = chart.Id, ["target"] = Path.Combine(testRoot, game + "-sheet.png") });
        using var image = File.OpenRead(file.Path);
        var header = new byte[24];
        image.ReadExactly(header);
        int height = System.Buffers.Binary.BinaryPrimitives.ReadInt32BigEndian(header[20..]);
        if (!header[..8].SequenceEqual(new byte[] {137,80,78,71,13,10,26,10}) ||
            height < ((BitmapImage)sheet.Source).PixelHeight)
            throw new Exception(game + " incomplete chart export");
    }

    // Optional fixture with local READY, results and a full turn before the audio tail.
    private async Task CheckSdvxScene(string folder) {
        ContentsList.SelectedItem=contents[0];
        await AwaitState(()=>songPreviewPane is { IsBusy:false },"SDVX preview");
        var pane=songPreviewPane!;
        pane.Player.IsMuted=true;
        pane.ChartPreview.IsChecked=true;
        await AwaitState(()=>!pane.IsBusy && pane.ChartView?.Timeline is { Sdvx:true,Play_end:>0 } &&
            pane.ChartView.Seek.IsEnabled,"SDVX stage");
        var panel=pane.ChartView!;
        var chart=panel.Timeline!;
        panel.ShowSettings();
        await AwaitState(()=>panel.Options is { ActualHeight:>0 },"SDVX settings");
        var switches=panel.Options!.Children.OfType<ToggleSwitch>().ToArray();
        void Set(string name,bool enabled) =>
            switches.Single(item=>AutomationProperties.GetName(item)==I18n.Tr(name)).IsOn=enabled;
        Set("准备动画",true);
        Set("结束动画",true);
        Set("判定线",false);
        if (!panel.ManualLoop || pane.Player.IsLoopingEnabled || panel.Tuning.Display.ShowRail)
            throw new Exception("SDVX timeline controls");
        Set("判定线",true);
        var start=panel.PlayFromStart(true);
        await AwaitState(()=>panel.Transitioning,"READY");
        await Task.Delay(600);
        pane.Pause();
        if (!panel.TransitionPaused) throw new Exception("READY did not pause");
        panel.PauseTransition(false);
        await start.WaitAsync(TimeSpan.FromSeconds(45));
        await AwaitState(()=>!panel.Transitioning && panel.Position>.05,"READY hands off to audio");
        pane.Pause();
        var turn=chart.Spins!.Last(row=>Math.Abs(row[3])==1);
        double mid=turn[0]+turn[1]*3/14;
        panel.Seek.Value=mid;
        await AwaitState(()=>Math.Abs(panel.Position-mid)<.05,"seek into SDVX spin");
        await Task.Delay(250);
        string shot=Path.Combine(folder,"sdvx-turn.png");
        File.WriteAllBytes(shot,[]);
        await CapturePreview(shot,panel);
        panel.Seek.Value=chart.Play_end-1;
        await AwaitState(()=>Math.Abs(panel.Position-(chart.Play_end-1))<.05,"seek before last event");
        pane.Player.Play();
        await AwaitState(()=>panel.Transitioning,"SDVX award");
        double awarded=pane.Player.PlaybackSession.Position.TotalSeconds;
        if (awarded<chart.Play_end-.05 || awarded>=chart.Play_end+.5)
            throw new Exception($"Result at {awarded}, last event at {chart.Play_end}");
        pane.Pause();
        if (!panel.TransitionPaused) throw new Exception("Result did not pause");
        panel.PauseTransition(false);
        double duration=pane.Player.PlaybackSession.NaturalDuration.TotalSeconds;
        if (duration>0 && duration-chart.Play_end<4) {
            await AwaitState(()=>panel.ScenePosition>duration+.10 || !panel.Transitioning,"SDVX post-roll");
            if (!panel.Transitioning || Math.Abs(panel.Position-duration)>.05)
                throw new Exception("Ending should keep moving with the scrubber at the audio duration");
            pane.Pause();
            await Task.Delay(80);
            double frozen=panel.ScenePosition;
            await Task.Delay(160);
            if (!panel.TransitionPaused || Math.Abs(panel.ScenePosition-frozen)>.01)
                throw new Exception("Post-roll did not pause");
            panel.PauseTransition(false);
            await AwaitState(()=>panel.ScenePosition>frozen+.05,"resume after audio end");
        }
        await AwaitState(()=>!panel.Transitioning,"SDVX result finished");
        pane.Pause();
        if (Environment.GetEnvironmentVariable("BEMANI_SDVX_MOVIE")=="1") {
            string movie=Path.Combine(folder,"chart-sdvx.mp4");
            panel.CloseSettings();
            pane.AudioRate!.SelectedIndex=4;
            await pane.ExportChart(movie,480,60);
            if (!File.Exists(movie) || new FileInfo(movie).Length<100000)
                throw new Exception("SDVX chart movie: "+pane.StatusText);
        }
        Set("准备动画",false);
        Set("结束动画",false);
    }

    private static void CheckSpeedModel() {
        var data=new ChartTimeline("dp",[],[],[],[[0,0,120,2],[1,2,240,4],[2,6,240,0],[3,6,240,4]],120,
            Enumerable.Repeat(300,19).Append(260).ToArray());
        foreach (var (t,state) in new[]{(1.049,1),(1.05,0),(1.10,1),(1.075,0)})
            if (ChartTimeline.HeldLaser(t,false)!=state || ChartTimeline.HeldLaser(t,true)!=2)
                throw new Exception("SDVX held laser phase or miss state mismatch");
        foreach (var scale in new[] {SdvxTrackScale.Length,SdvxTrackScale.Position}) {
            if (scale.Stored(100)!=scale.Base || scale.Percent(scale.Base)!=100 || scale.Stored(0)!=scale.Min ||
                SdvxTrackScale.Snapped(99)!=100 || SdvxTrackScale.Snapped(100.8)!=100 || SdvxTrackScale.Snapped(102)!=102)
                throw new Exception("SDVX calibrated scale or snap mismatch");
            foreach (double percent in new[] {93d,99.8,100.25,111.2})
                if (scale.Percent(scale.Stored(percent))!=percent) throw new Exception("SDVX scale did not round-trip");
        }
        if (Math.Abs(SdvxCameraView.VisibleBeats*.1-.7083333333)>1e-6)
            throw new Exception("SDVX visible note range mismatch");
        foreach (double far in new[] {.097928,.17,1,1.9,3})
        foreach (double h in new[] {400d,800,1200}) {
            double previous=double.NegativeInfinity;
            for (int step=-25;step<=10;step++) {
                double row=ChartSurface.ApproachRow(step/100d,h,far);
                var tip=ChartSurface.LaserTip(row,h,far,90);
                double plate=row+2.45*tip.Half;
                double front=plate+ChartSurface.LaserTip(plate,h,far,90).Length;
                if (front<=previous || tip.Half<=0 || step==-25 && front>=0 || step==0 && (row!=0 || front<=0))
                    throw new Exception("SDVX horizon clipping mismatch");
                previous=front;
            }
        }
        if (Math.Abs(ChartSurface.LaserTip(0,800,.17,60).Length-800*.017/.917)>1e-8)
            throw new Exception("SDVX marker position mismatch");
        double[] sweep=[0,6,0,1,0];
        if (ChartTimeline.VisibleLaser(sweep,-1,2.25)!=(0,2.25,1,.625) ||
            ChartTimeline.VisibleLaser(sweep,1.5,4.5)!=(1.5,4.5,.75,.25) ||
            ChartTimeline.VisibleLaser(sweep,3,8)!=(3,6,.5,0) ||
            ChartTimeline.VisibleLaser([0,8,0,-.5,1.5],1,7)!=(1,7,-.25,1.25) ||
            ChartTimeline.VisibleLaser([1,1,1,1.5,-.5],0,2)!=(1,1,1.5,-.5) ||
            ChartTimeline.VisibleLaser([1,1,1,0,1],0,2)!=(1,1,0,1))
            throw new Exception("SDVX laser clipping changed slope or slam");
        var down=ChartVisuals.Default with { Lane=.25 };
        var up=ChartVisuals.Default with { Lane=-.25 };
        if (down.LaneCut(1,1,0)!=.25 || up.LaneCut(1,1,0)!=.75 ||
            down.LaneCut(.17,1,0)>=.06 || down.LaneCut(1,.5,0)!=0)
            throw new Exception("LaneY ignored direction, depth or the clipped view");
        var roll=data with {
            Layout="sdvx",Spins=[[1,7,6,1],[9,4,7,-3],[14,1,7,-.5]],
            Camera=[[0,2,2,.17,1,1],[15,2,2,.17,1,1],[17,362,2,.17,1,1],[18,362,2,.21,.91,1.14,1],[19,452,2,1.01,.5,3,.65]]
        };
        foreach (var (second,degrees) in new[]{(1.75,92),(2.5,182),(3.25,272),(10.5,-538),(16d,182)}) {
            var pose=roll.View(second,true);
            if (Math.Abs(pose.Angle-degrees)>.01 || Math.Abs(pose.Deck)>40 ||
                (second<15 && Math.Abs(pose.Deck-2)<1) || roll.View(second,false).Deck!=0)
                throw new Exception("The controller must tilt independently of a full turn");
        }
        var distant=roll.View(18,true);
        var still=roll.View(18,false);
        if (Math.Abs(distant.Width-.91)>.001 || Math.Abs(distant.Length-1.14)>.001 || Math.Abs(distant.Far-.21)>.001 ||
            still.Angle!=0 || still.Width!=1 || still.Length!=1)
            throw new Exception("The authored projection or the track effects switch was ignored");
        var vertical=roll.View(19,true);
        if (vertical.Travel!=.65 || vertical.Far<=1 || vertical.Length!=3 || distant.Travel!=1 ||
            Math.Abs(roll.View(18.5,true).Travel-.825)>.0001 || roll.View(18.5,false).Travel!=1)
            throw new Exception("The projected lane and visible note interval are out of sync");
        if (roll.View(1.5,true).Deck<31 || roll.View(4.5,true).Deck>-8.5)
            throw new Exception("Missing controller kick or rebound");
        foreach (double time in new[]{1d,4,8,9,12,13}) {
            var pose=roll.View(time,true);
            if (Math.Abs(Math.IEEERemainder(pose.Angle-2,360))>.001 ||
                (time!=4 && time!=12 && Math.Abs(pose.Deck-2)>.001))
                throw new Exception("The field or controller did not return to the automatic tilt");
        }
        var simulated=new SdvxRun([],"crash",0,[[],[],[],[],[],[],[1,2]],[[0,2,-499],[.1,1,227],[.2,0,0]]);
        if (roll.View(2.5,true,simulated).Angle!=2 || roll.View(14.21,true).Deck is < -27 or > -22 ||
            roll.View(14.21,true).Angle>=-57 ||
            simulated.Feedback(.74,2,.75)?[2]!=-499 || simulated.Feedback(.76,1,.75)?[2]!=227 ||
            simulated.Feedback(.75,2,.75)!=null) throw new Exception("SDVX swing, miss or timing feedback drift");
        var sdvx=new ChartTuning("sdvx");
        for (int i=0;i<3;i++) sdvx.SetCover(i,100);
        if (sdvx.Covers.Sum()!=0) throw new Exception("SDVX lane covers must be disabled");
        var display=new SdvxDisplay();
        if (display.Track!=0 || display.Score!=3 || display.Judgment!=1 || display.Ready || display.Ending || !display.Combo)
            throw new Exception("SDVX defaults changed");
        if (display.Gauge!="effective" || display.Ars || !display.AutoGauge ||
            SdvxRate.Automatic("effective",0,100)!=0 || SdvxRate.Automatic("effective",49,100)!=70 ||
            SdvxRate.Automatic("effective",70,100)!=100 || SdvxRate.Automatic("effective",100,100)!=100 ||
            SdvxRate.Automatic("maxxive",0,100)!=100)
            throw new Exception("Automatic rate must be independent of CHAIN visibility");
        foreach (var (hp,text) in new[] { (0d,"0.00"),(.05,"0.05"),(9.09,"9.09"),(9.999,"9.99"),
                                         (10d,"10.0"),(99.99,"99.9"),(100d,"100") })
            if (SdvxRate.Percentage(hp,6)!=text || SdvxRate.Percentage(hp,7)!=text)
                throw new Exception($"Incorrect rate percentage at {hp}");
        if (SdvxRate.Percentage(9.99,5)!="9") throw new Exception("Incorrect legacy rate percentage");
        if (SdvxRate.Cleared("effective",69) || !SdvxRate.Cleared("effective",70) ||
            SdvxRate.Cleared("excessive",0) || !SdvxRate.Cleared("maxxive",1))
            throw new Exception("Result threshold disagrees with the active rate");
        var clips=new Dictionary<string,double> { ["ultimate"]=1,["perfect"]=1,["perfect_s"]=1 };
        if (SdvxRate.Result(display with { Judgment=0 },"effective",100,clips)!="ultimate" ||
            SdvxRate.Result(display,"effective",100,clips)!="perfect" ||
            SdvxRate.Result(display with { Judgment=2 },"effective",100,clips)!="perfect_s" ||
            SdvxRate.Result(display with { AutoGauge=false },"maxxive",1,clips)!="complete" ||
            SdvxRate.Result(display with { AutoGauge=false },"maxxive",0,clips)!="crash")
            throw new Exception("Incorrect automatic or manual SDVX ending");
        clips.Remove("perfect_s");
        if (SdvxRate.Result(display with { Judgment=2 },"effective",100,clips)!="perfect")
            throw new Exception("Missing 5th-edition ending fallback");
        var weights=SdvxWeights.Default.With(0,0).With(1,0).With(2,0).With(3,0);
        if (weights.Sum!=25 || weights.Error!=25 || SdvxWeights.Parse(weights.Save())!=weights)
            throw new Exception("Custom judgement mix lost the last enabled outcome");
        var random=display with { Judgment=3,RandomMode=5,Weights=weights };
        var query=SdvxRunKey.For("preview.vox",random,122,[]);
        if (query.Mode!="custom" || query!=SdvxRunKey.For("preview.vox",random with { Score=3 },122,[]) ||
            query==SdvxRunKey.For("preview.vox",random,123,[]))
            throw new Exception("Changing score mode rerolled judgements");
        var sequence=new SdvxRun([[1,0,1,50,5,26,0,1,2],[1,2,2,100,9,28,0,2,5],[2,3,0,100,9,22,0,2,2]],"crash",15);
        if (sequence.At(.9)!=null || sequence.At(1)?[2]!=2 || sequence.At(2)?[7]!=2 ||
            sequence.Grade(1,2)!=0 || sequence.Grade(1,5)!=2 || sequence.Grade(2,2)!=3)
            throw new Exception("Judgement lookup lost a chord, reset or lane");
        var rates=SdvxRate.Available(key=>key is "gauge_effective" or "gauge_fill_effective" or
            "gauge_excessive" or "gauge_fill_excessive" or "gauge_maxxive");
        if (rates.Length!=2 || SdvxRate.Resolve("maxxive",rates)!="effective" || SdvxRate.Resolve("",rates)!="")
            throw new Exception("Incomplete gauge offered in edition menu");
        foreach (string rate in new[]{"excessive","maxxive","permissive"}) {
            sdvx.Display=new SdvxDisplay(Gauge:rate,AutoGauge:false);
            sdvx.GaugeValue=0;
            if (sdvx.ApplyArs()) throw new Exception("Inactive ARS changed the gauge");
            sdvx.Display=sdvx.Display with { Ars=true };
            sdvx.GaugeValue=1;
            if (sdvx.ApplyArs()) throw new Exception("ARS triggered before zero");
            sdvx.GaugeValue=0;
            string fallback=rate switch { "maxxive"=>"excessive", "excessive"=>"effective", _=>rate };
            if (sdvx.ApplyArs()!=(rate!="permissive") || sdvx.Display.Gauge!=fallback)
                throw new Exception("ARS failed on "+rate);
        }
        if (ChartTrack.LowerBound([.25,.5,.5,1],Math.BitIncrement(.5))!=3)
            throw new Exception("Chord chain did not count all simultaneous hits");
        var cue=new SdvxSkin.Notice(0,1,2,4,["intro","loop","end"]);
        double[] starts=[1];
        if (cue.At(starts,.55,-1,out _)!=null || cue.At(starts,.05,0,out double fade)!="intro" ||
            fade<=0 || fade>=1 || cue.At(starts,.8,0,out _)!="loop" || cue.At(starts,1,0,out _)!="end" ||
            cue.At(starts,1.25,0,out _)!="end" || cue.At(starts,1.5,0,out _)!=null)
            throw new Exception("Laser notice timing");
        var rail=new SdvxSkin.Sprite(138,2,Enumerable.Repeat(0x80604020u,138).Concat(new uint[138]).ToArray());
        rail.PreparePerspective();
        if (rail.HalfWidth?.HalfWidth is not { Width:34 } mip || mip.Pixels[33]!=0x80604020u || mip.Pixels[34]!=0)
            throw new Exception("Projected note texture bled across scanlines");
        var tuning=new ChartTuning("dp");
        if (data.Beat(.5)!=1 || data.Beat(1.5)!=4 || data.Beat(2.9)!=6 || data.Seconds(6)!=3 || data.Seconds(8)!=3.5 ||
            tuning.Readout(data,120)!=300 || tuning.Readout(data,240)!=150)
            throw new Exception("Tempo changes or stops drifted from the audio clock");
        Array.Reverse(tuning.Left);
        if (!tuning.Columns().SequenceEqual(new[]{0,7,6,5,4,3,2,1,8,9,10,11,12,13,14,15}))
            throw new Exception("Key order moved scratch");
        tuning.SetCover(0,200); tuning.SetCover(1,150); tuning.SetCover(2,50);
        if (tuning.Readout(data,120)!=300) throw new Exception("FHS lost green number");
        tuning.Mode=SpeedMode.NHS; tuning.Level=20;
        if (tuning.Readout(data,120)!=156) throw new Exception("Normal speed level");
        tuning.Mode=SpeedMode.Classic; tuning.SetSpeed(2,240);
        if (tuning.Readout(data,120)!=435) throw new Exception("Classic multiplier");
        tuning.SetGreen(282,240);
        if (tuning.Readout(data,120)!=564) throw new Exception("Green number failed to follow tempo");
        tuning.SetCover(1,999);
        if (tuning.Covers.Sum()!=999) throw new Exception("Cover exceeded lane");
    }

    private static void CheckIidxMovies() {
        var slots=new Dictionary<string,double[]> {
            ["movie_1p"]=[560,0,1120,630],
            ["movie_dp"]=[0,0,400,225], ["movie_1_dp"]=[0,225,400,225],
            ["movie_2_dp"]=[1520,0,400,225], ["movie_3_dp"]=[1520,225,400,225]
        };
        var dp=IidxPlayfield.MovieAreas(slots,"dp");
        if (dp.Length!=4 || dp[1][1]!=225 || dp[2][0]!=1520 ||
            IidxPlayfield.MovieAreas(slots,"1p").Length!=1)
            throw new Exception("IIDX SP/DP movie windows");
        slots["movie_right_dp"]=slots["movie_2_dp"]; slots["movie_right_1_dp"]=slots["movie_3_dp"];
        slots.Remove("movie_2_dp"); slots.Remove("movie_3_dp");
        if (!IidxPlayfield.MovieAreas(slots,"dp").SequenceEqual(dp.Take(2)))
            throw new Exception("IIDX graph should retain both left movies");
        if (!IidxPlayfield.MovieAreas(slots,"dp",true).SequenceEqual(dp.Skip(2)) ||
            IidxPlayfield.MovieAreas(slots,"1p",dx:200)[0][0]!=760 || slots["movie_1p"][0]!=560)
            throw new Exception("IIDX graph export coordinates");
        double middle=IidxPlayfield.GraphPosition(0,true,.25);
        if (Math.Abs(middle-Math.Sqrt(.5))>1e-9 || IidxPlayfield.GraphPosition(middle,false,0)!=middle ||
            IidxPlayfield.GraphPosition(middle,false,.5)!=0 || IidxPlayfield.GraphPosition(0,true,.5)!=1)
            throw new Exception("IIDX graph transition and reversal");
    }

    private async Task CheckChartPreviews(string testRoot)
    {
        CheckSpeedModel();
        CheckIidxMovies();
        double[][] duet=[[1,3,0],[2,2,8],[2,2,15],[4,5,7]];
        if (!IidxPlayfield.HitTimes(duet).SequenceEqual([1d,2,2,3,4,5]) ||
            !IidxPlayfield.HitTimes(duet,false).SequenceEqual([1d,3,4,5]) ||
            !IidxPlayfield.HitTimes(duet,true).SequenceEqual([2d,2]) ||
            IidxPlayfield.JudgmentPhase(.25,true)!=2 || IidxPlayfield.JudgmentPhase(.5,true)!=-1 ||
            IidxPlayfield.JudgmentPhase(.25,false)!=-1 || IidxPlayfield.JudgmentPhase(-.01,true)!=-1)
            throw new Exception("IIDX independent DP judgments and hold releases");
        SmokeTrace("IIDX DP judgment times and classic animation");
        if (IidxPlayfield.ComboLayout(293,3,true)!=(78d,312d,55d) ||
            IidxPlayfield.ComboLayout(292.5,3,false)!=(73.5,312d,55.5))
            throw new Exception("IIDX judge padding affected combo placement");
        var defaults=new ChartTuning("sp");
        if (defaults.Goal1!=new IidxTarget("EX",0) || defaults.Goal2!=new IidxTarget("AAA") ||
            defaults.Goal2.Score(1000)!=889 || new IidxTarget("EX",3100).Score(3000)!=3000 ||
            IidxPlayfield.GraphScore(8)!="   8" || IidxPlayfield.GraphDelta(-91)!="  -91" ||
            IidxPlayfield.GraphDelta(1234)!="+1234" || IidxPlayfield.GraphDelta(-91,true)!="-0091" ||
            IidxPlayfield.GraphDelta(0,true)!="+0000")
            throw new Exception("IIDX graph target or score spacing");
        if (new IidxTarget("AAA+").Score(1000)!=945 || new IidxTarget("AA+").Score(1000)!=834 ||
            new IidxTarget("A+").Score(1000)!=723 || new IidxTarget("AAA+").Caption(1000)!="LV AAA+" ||
            defaults.Goal2.Caption(1000)!="LV AAA" || new IidxTarget("MAX").Caption(1000)!="DJ 100%" ||
            new IidxTarget("EX",935).Caption(1000)!="DJ 93.5%")
            throw new Exception("IIDX target caption or midpoint");
        var percent=new IidxTarget("%");
        if (percent.Custom!=850 || percent.Caption(3000)!="DJ 85%" || percent.Score(3001)!=2551 ||
            new IidxTarget("%",855).Caption(3000)!="DJ 85.5%" || new IidxTarget("%",1001).Score(2000)!=2000 ||
            new IidxTarget("jiko").Score(3000,2170)!=2170 || new IidxTarget("jiko").ShowThird ||
            !IidxTarget.Basic.SequenceEqual(new[]{"MAX","AAA+","AAA","AA+","AA","A+","A","EX"}) ||
            percent.Available(false)!=defaults.Goal2)
            throw new Exception("IIDX target choices, percentage or best score");
        foreach (string name in new[]{"rival_average","alave","loave","danav","ghost"}) {
            var reference=new IidxTarget(name,1750);
            if (!reference.Reference || !reference.Manual || !reference.ShowThird || reference.Score(2000)!=1750 ||
                reference.Available(false)!=defaults.Goal2 || reference.Available(true)!=reference)
                throw new Exception("IIDX reference target "+name);
        }
        var folder = Directory.CreateDirectory(Path.Combine(testRoot,"charts-"+Guid.NewGuid())).FullName;
        var wav = Path.Combine(folder,"notes.wav");
        using (var file = new BinaryWriter(File.Create(wav))) {
            const int bytes = 44100*2*4;
            file.Write("RIFF"u8); file.Write(bytes+36); file.Write("WAVEfmt "u8); file.Write(16);
            file.Write((short)1); file.Write((short)1); file.Write(44100); file.Write(88200);
            file.Write((short)2); file.Write((short)16); file.Write("data"u8); file.Write(bytes);
            file.Write(new byte[bytes]);
        }
        var path = Path.Combine(folder,"test.bms");
        File.WriteAllText(path,"#TITLE Demo\n#BPM 120\n#WAV01 notes.wav\n#00001:01\n#00051:01000100\n#00122:0101\n");
        SongPreviewHost.Visibility = Visibility.Visible;
        PreviewGrid.Visibility = Visibility.Collapsed;
        try {
            using (var bms = new BmsChartPreview()) {
                SongPreviewHost.Children.Add(bms);
                try {
                    await bms.Load(home,path);
                    if (bms.Chart.Timeline is not { Layout:"dp",Notes.Length:3 } data || bms.Player.Source is null ||
                        new ChartTrack(data.Notes).Visible(0.5,0.9).Length != 1)
                        throw new Exception("BMS long note or audio missing");
                    await AwaitState(()=>bms.Player.PlaybackSession.NaturalDuration.TotalSeconds>=4,"BMS mixed audio");
                    await AwaitState(()=>bms.Chart.Seek.IsEnabled && bms.Chart.Seek.ActualWidth>80,"BMS seek controls");
                    bms.Chart.AudioRate!.SelectedIndex=0;
                    if (bms.Player.PlaybackSession.PlaybackRate!=.5 || bms.Player.PlaybackSession.PlaybackState==Windows.Media.Playback.MediaPlaybackState.Playing)
                        throw new Exception("BMS speed started paused audio");
                    bms.Chart.Seek.Value=.6;
                    await AwaitState(()=>Math.Abs(bms.Chart.Position-.6)<.05,"BMS paused seek");
                    string capture=Path.Combine(testRoot,"chart-bms.png"); File.WriteAllBytes(capture,[]);
                    await CapturePreview(capture,bms);
                    bms.Chart.ShowSettings();
                    await AwaitState(()=>bms.Chart.Options is { ActualHeight:>120 },"chart settings");
                    var opts=bms.Chart.Options!;
                    opts.ModeChoice.SelectedIndex=0; opts.SideChoice.SelectedItem="2P";
                    if (bms.Chart.Tuning.Mode!=SpeedMode.NHS || bms.Chart.Tuning.Columns().Length!=8 || bms.Chart.Tuning.Columns().Last()!=15)
                        throw new Exception("DP deck selection or speed mode");
                    var editor=opts.Green;
                    if (!editor.Focus(FocusState.Programmatic)) throw new Exception("Cannot edit green number");
                    await AwaitState(()=>editor.FocusState!=FocusState.Unfocused,"focus green number",seconds:5);
                    await Task.Delay(60);
                    editor.Text="277";
                    await Task.Delay(50);
                    if (!opts.ModeChoice.Focus(FocusState.Programmatic)) throw new Exception("Focus did not leave green editor");
                    await AwaitState(()=>editor.FocusState==FocusState.Unfocused && opts.Value.Green==277,
                        "initial green number commit on blur",5);

                    opts.SideChoice.SelectedItem="DP";
                    if (bms.Chart.Tuning.Mode!=SpeedMode.FHS || bms.Chart.Tuning.Green!=277 || Math.Abs(bms.Chart.Position-.6)>.05)
                        throw new Exception("Changing green number moved the player");
                    if (!editor.Focus(FocusState.Programmatic)) throw new Exception("Cannot edit green number");
                    await Task.Delay(60);
                    foreach (var draft in new[]{"2","27"}) {
                        editor.Text=draft; opts.SetTempo(240); opts.SetTempo(125);
                        await Task.Delay(30);
                        if (editor.Text!=draft || opts.Value.Green!=277) throw new Exception("BPM update overwrote green number draft");
                    }
                    editor.Text="279"; opts.ModeChoice.Focus(FocusState.Programmatic);
                    await AwaitState(()=>opts.Value.Green==279,"green number commit on blur");
                    opts.SetTempo(120);
                    string options=Path.Combine(testRoot,"chart-options.png"); File.WriteAllBytes(options,[]);
                    await Task.Delay(270); await CapturePreview(options,opts);
                    bms.Chart.CloseSettings(); await Task.Delay(200);
                    bms.Chart.AudioRate!.SelectedIndex=4;
                    string movie=Path.Combine(testRoot,"chart-bms.mp4");
                    await bms.ExportChart(movie,480,60);
                    if (!File.Exists(movie) || new FileInfo(movie).Length<2048 || Math.Abs(bms.Chart.Position-.6)>.05)
                        throw new Exception("BMS chart movie: "+bms.StatusText);
                } finally { SongPreviewHost.Children.Remove(bms); }
            }
            File.WriteAllText(Path.Combine(folder,"notes_3e.vox"),
                "#FORMAT VERSION\n13\n#END\n#BPM INFO\n001,01,00 120 4\n#END\n"+
                "#TRACK3\n001,03,00 72 0\n#END\n#TRACK7\n001,04,00 48 0\n#END\n"+
                "#TRACK1\n001,01,00 0.0 1 0 0 1 4\n001,04,00 1.0 0 0 0\n001,04,00 0.3 0 0 0\n002,01,00 0.3 2 0 0\n#END\n"+
                "#TRACK8\n001,03,00 1.0 1 0 0\n002,02,00 0.2 2 0 0\n#END\n");
            using var pane = new SongStudioPane(home,new ExportContext(wav,wav,[folder],[]),"gpu",InitializePicker,_=>{},previewOnly:true);
            SongPreviewHost.Children.Add(pane);
            try {
                await pane.OpenPreview();
                pane.ChartPreview.IsChecked = true;
                await AwaitState(()=>!pane.IsBusy && pane.ChartView?.Timeline is { Layout:"sdvx",Lasers.Length:15,Notes.Length:2 },
                    "SDVX laser and button preview");
                var audio=pane.Player.Source;
                var timeline=pane.ChartView!.Timeline!;
                if (pane.AudioRate?.SelectedIndex!=2 || pane.ChartView.Tuning.Readout(timeline,timeline.Reference)!=6)
                    throw new Exception("SDVX speed default");
                pane.Player.IsMuted = true; pane.Player.Play();
                double[] rates=[.5,.75,1,1.25,2];
                for (int i=0;i<rates.Length;i++) {
                    pane.AudioRate.SelectedIndex=i;
                    await AwaitState(()=>pane.Player.PlaybackSession.PlaybackRate==rates[i],"audio rate "+rates[i],4);
                    await Task.Delay(95);
                }
                if (!ReferenceEquals(audio,pane.Player.Source) || !ReferenceEquals(timeline,pane.ChartView.Timeline))
                    throw new Exception("Changing speed reloaded the timeline or audio");
                pane.AudioRate.SelectedIndex=2;
                await AwaitState(()=>pane.ChartView!.Position>.35,"chart follows preview clock");
                pane.Player.Pause(); await Task.Delay(160);
                if (Math.Abs(pane.ChartView!.Position-pane.Player.PlaybackSession.Position.TotalSeconds)>.08)
                    throw new Exception("SDVX chart kept moving after pause");
                string capture=Path.Combine(testRoot,"chart-sdvx.png"); File.WriteAllBytes(capture,[]);
                await CapturePreview(capture,pane);
                var chart=pane.ChartView!;
                chart.ShowSettings();
                await AwaitState(()=>chart.Options is { ActualHeight:>140 },"laser settings");
                var palette=chart.Options!;
                if (!chart.Tuning.Lasers.SequenceEqual(new[]{0,1})) throw new Exception("Laser defaults");
                palette.SetLaser(0,2); palette.SetLaser(1,3);
                if (!chart.Tuning.Lasers.SequenceEqual(new[]{2,3}) || !new ChartTuning("sdvx").Lasers.SequenceEqual(new[]{2,3}) ||
                    !ReferenceEquals(audio,pane.Player.Source) || !ReferenceEquals(timeline,chart.Timeline))
                    throw new Exception("Laser colors changed playback or were lost");
                string laserSettings=Path.Combine(testRoot,"chart-lasers.png"); File.WriteAllBytes(laserSettings,[]);
                await Task.Delay(220); await CapturePreview(laserSettings,palette);
                chart.CloseSettings();
                await Task.Delay(180);
                string laserColors=Path.Combine(testRoot,"chart-colors.png"); File.WriteAllBytes(laserColors,[]);
                await CapturePreview(laserColors,pane);
                LaserPalette.Save([0,1]);
                await CheckProfileDraft(timeline);
            } finally { SongPreviewHost.Children.Remove(pane); }
        } finally {
            SongPreviewHost.Visibility = Visibility.Collapsed;
            PreviewGrid.Visibility = Visibility.Visible;
        }
    }

    private async Task CheckSongControlBackground()
    {
        if (PreviewGrid.Visibility != Visibility.Collapsed || SongPreviewHost.Visibility != Visibility.Visible ||
            SongPreviewHost.Background is not SolidColorBrush brush)
            throw new Exception("Song controls still share the resource preview canvas");

        Root.UpdateLayout();
        var image = new RenderTargetBitmap();
        await image.RenderAsync(SongPreviewHost);
        var buffer = await image.GetPixelsAsync();
        var pixels = new byte[buffer.Length];
        using (var reader = DataReader.FromBuffer(buffer)) reader.ReadBytes(pixels);
        var expected = brush.Color;
        int width = image.PixelWidth, height = image.PixelHeight;
        if (width < 16 || height < 16 || expected.A != 255)
            throw new Exception("Song preview surface is missing or translucent");
        foreach (int y in new[] { 4, height / 2, height - 5 }) {
            int offset = (y * width + 4) * 4;
            if (pixels[offset] != expected.B || pixels[offset + 1] != expected.G ||
                pixels[offset + 2] != expected.R || pixels[offset + 3] != 255)
                throw new Exception("The song control background rendered over the preview canvas");
        }
    }

    private async Task<Dictionary<string,object>> RunMediaSmoke(string dataRoot, string testRoot)
    {
        string s3p = System.IO.Path.Combine(dataRoot,"34_S3PTest","data","sound","20032.s3p");
        await Open(s3p);
        await AwaitState(() => package is not null && !working && previewKind == "audio","S3P song bank");
        if (!SongExportMenuItem.IsEnabled) throw new Exception("S3P full-song command disabled");
        if (package?.Song_preview != true || !contents.Any(c => c.Type == "song")) throw new Exception("Main audio package lost complete-song preview row");
        ContentsList.SelectedItem = contents.First(c => c.Type == "song");
        await AwaitState(() => songPreviewPane is { IsBusy:false } && songPreviewPane.Player.PlaybackSession.NaturalDuration.TotalSeconds > 0,"main song preview");
        var localizedPane=songPreviewPane!;var localizedSource=localizedPane.Player.Source;
        I18n.SetLanguage("en",false);ApplyLanguage();
        if(PreviewTitle.Text!="Full song preview"||contents.First(c=>c.Type=="song").DisplayName!="Full song preview"||localizedPane.StatusText!="Ready")throw new Exception("Full song preview was not localized");
        if(!ReferenceEquals(localizedPane,songPreviewPane)||!ReferenceEquals(localizedSource,localizedPane.Player.Source))throw new Exception("Language change restarted song preview");
        var appearance = Root.RequestedTheme;
        var backdrop = BackgroundChoice.SelectedIndex;
        try {
            foreach (var theme in new[] { ElementTheme.Light, ElementTheme.Dark }) {
                ApplyAppearance(theme);
                await AwaitState(() => localizedPane.ActualTheme == theme, "song controls " + theme, seconds: 5);
                BackgroundChoice.SelectedIndex = 0;
                await CheckSongControlBackground();
                BackgroundChoice.SelectedIndex = theme == ElementTheme.Light ? 1 : 2;
                await CheckSongControlBackground();
            }
            string dark = Path.Combine(testRoot, "song-preview-dark.png");
            File.WriteAllBytes(dark, Array.Empty<byte>());
            await CapturePreview(dark);
        } finally {
            BackgroundChoice.SelectedIndex = backdrop;
            ApplyAppearance(appearance);
        }
        Root.UpdateLayout();string songEnglish=System.IO.Path.Combine(testRoot,"song-preview-en.png");File.WriteAllBytes(songEnglish,Array.Empty<byte>());await CapturePreview(songEnglish);
        var stateVisibility=localizedPane.LayerStates.Visibility;var gaugeVisibility=localizedPane.LayerGauge.Visibility;
        localizedPane.LayerStates.Visibility=localizedPane.LayerGauge.Visibility=Visibility.Visible;
        foreach(double height in new[]{220.0,260.0,380.0}) {
            SongPreviewHost.Height=height;Root.UpdateLayout();
            var bar=localizedPane.CommandsPanel;
            var bounds=bar.TransformToVisual(SongPreviewHost).TransformBounds(new Windows.Foundation.Rect(0,0,bar.ActualWidth,bar.ActualHeight));
            if(bar.ActualHeight<25 || bounds.Bottom>SongPreviewHost.ActualHeight-10 || bounds.Top<0)throw new Exception("Song preview footer clipped at "+height);
            var videoBounds=localizedPane.PlayerPanel.TransformToVisual(SongPreviewHost).TransformBounds(new Windows.Foundation.Rect(0,0,localizedPane.PlayerPanel.ActualWidth,localizedPane.PlayerPanel.ActualHeight));
            if(videoBounds.Bottom>bounds.Top-8)throw new Exception("Video covers the preview footer at "+height);
        }
        SongPreviewHost.Height=double.NaN;localizedPane.LayerStates.Visibility=stateVisibility;localizedPane.LayerGauge.Visibility=gaugeVisibility;Root.UpdateLayout();
        if (localizedPane.ChartView is not null || localizedPane.ChartPreview.Content as string!="Chart preview")
            throw new Exception("Chart should be opt-in and localized");
        localizedPane.ChartPreview.IsChecked=true;
        await AwaitState(()=>!localizedPane.IsBusy && localizedPane.ChartView?.Timeline is { Layout:"sp",Notes.Length:>0 } &&
            localizedPane.ChartView.ActualHeight>30,"IIDX chart preview");
        if (!ReferenceEquals(localizedSource,localizedPane.Player.Source)) throw new Exception("Chart toggle reloaded audio");
        string chartImage=Path.Combine(testRoot,"chart-preview.png"); File.WriteAllBytes(chartImage,[]);
        await CapturePreview(chartImage);
        I18n.SetLanguage("zh-Hans",false);ApplyLanguage();
        if (localizedPane.ChartPreview.Content as string!="谱面预览") throw new Exception("Chart label did not switch language");
        if(PreviewTitle.Text!="完整乐曲预览"||localizedPane.StatusText!="就绪")throw new Exception("Song preview did not restore Chinese");
        if (songPreviewPane!.BGAPlayback.IsChecked == true || songPreviewPane.LayerPlayback.IsChecked == true || !songPreviewPane.HasPreviewUI)
            throw new Exception("Main song preview did not default to audio");
        songPreviewPane.AudioRate!.SelectedIndex=3;
        songPreviewPane.Player.PlaybackSession.Position = TimeSpan.FromSeconds(.5);
        songPreviewPane.BGAPlayback.IsChecked = true;
        await AwaitState(() => songPreviewPane is { IsBusy:false } && songPreviewPane.Player.PlaybackSession.NaturalVideoWidth > 0,"main BGA checkbox");
        await CheckSongControlBackground();
        await AwaitState(()=>localizedPane.Player.PlaybackSession.PlaybackRate==1.25,"BGA preserves audio speed",5);
        if (localizedPane.ChartView!.ActualWidth<=0 || localizedPane.PlayerPanel.ActualWidth<=0)
            throw new Exception("Movie or chart disappeared in side-by-side preview");
        string sideBySide=Path.Combine(testRoot,"chart-side.png"); File.WriteAllBytes(sideBySide,[]); await CapturePreview(sideBySide,localizedPane);
        localizedPane.ChartPreview.IsChecked=false;
        if (localizedPane.ChartView is not null) throw new Exception("Chart did not close");
        if (songPreviewPane!.Player.PlaybackSession.PlaybackState == Windows.Media.Playback.MediaPlaybackState.Playing) throw new Exception("BGA checkbox started paused playback");
        songPreviewPane.LayerPlayback.IsChecked = true;
        await AwaitState(() => songPreviewPane is { IsBusy:false } && songPreviewPane.LayerAnimations.SelectedItem is LayerChoice { Id:-2, Name:"跟随谱面" },"main Layer checkbox");
        ContentsList.SelectedItem = contents.First(c => c.Type == "asset" && package.Assets.Any(a => a.Id == c.Index && a.Kind == "音频"));
        await AwaitState(() => songPreviewPane is null && !working && previewKind == "audio","leave main song preview");
        if (PreviewGrid.Visibility != Visibility.Visible || SongPreviewHost.Visibility != Visibility.Collapsed || !BackgroundChoice.IsEnabled)
            throw new Exception("The resource preview background did not return");
        await CheckChartPreviews(testRoot);
        using (var s3pPane = new SongStudioPane(home,await Request<ExportContext>("export_context"),"gpu",InitializePicker,_ => {})) {
            if (s3pPane.HasPreviewUI) throw new Exception("Export window still contains a player");
            await s3pPane.Initialize(true);
            if (s3pPane.OriginalAudio || s3pPane.StatusText != "就绪") throw new Exception("S3P did not default to full song");
            string output = System.IO.Path.Combine(testRoot,"s3p-" + Guid.NewGuid() + ".wav");
            await s3pPane.Export(output,false);
            using var native = new Windows.Media.Playback.MediaPlayer();
            native.Source = Windows.Media.Core.MediaSource.CreateFromUri(new Uri(output));
            await AwaitState(() => native.PlaybackSession.NaturalDuration.TotalSeconds > 0,"S3P full song with late key");
            if (native.PlaybackSession.NaturalDuration.TotalSeconds < 1.99) throw new Exception("S3P was truncated to first track");
            string movie = System.IO.Path.Combine(testRoot,"s3p-" + Guid.NewGuid() + ".mp4");
            await s3pPane.Export(movie,true);
            if (!File.Exists(movie)) throw new Exception("S3P BGA export: " + s3pPane.StatusText);
        }
        string game = System.IO.Path.Combine(dataRoot,"20_MediaTest","data");
        await Scan(game); FileSearch.Text = "Ascalon";
        await AwaitState(() => FilesList.ItemsSource is List<FileEntry> list && list.Count == 3,"song title search");
        var matches = (List<FileEntry>)FilesList.ItemsSource;
        if (!matches.Any(f => f.Kind == "音频类文件") || !matches.Any(f => f.Kind == "BGA") || !matches.Any(f => f.Relative.Contains("graphic")))
            throw new Exception("曲名未对应音频、BGA 与 Layer");
        FileSearch.Text = "qrispy";
        await AwaitState(() => FilesList.ItemsSource is List<FileEntry> artists && artists.Count == 3,"composer search");
        FileSearch.Text = ""; FilterFiles();
        string boss=System.IO.Path.Combine(dataRoot,"27_BossTest/data/sound/26007.s3p");
        if(File.Exists(boss)) {
            await Open(boss);await AwaitState(()=>package?.Path.EndsWith("26007.s3p")==true && !working,"boss audio");
            using var bossPane=new SongStudioPane(home,await Request<ExportContext>("export_context"),"gpu",InitializePicker,_=>{});
            await bossPane.Initialize(true);bossPane.VideoMode=true;
            await bossPane.Preview(true,false);
            if(bossPane.LayerStates.ItemsSource is not List<LayerState> states || !states.Select(s=>s.Name).SequenceEqual(new[]{"Clear","Failed"}) || bossPane.LayerStates.SelectedItem is not LayerState {Id:"clear"} || bossPane.LayerGauge.Visibility!=Visibility.Visible)
                throw new Exception("Boss states or HP controls missing");
            bossPane.LayerStates.SelectedItem=states.First(s=>s.Id=="failed");bossPane.LayerGauge.Value=50;
            await bossPane.Preview(true,false);
            if(bossPane.StatusText!="就绪")throw new Exception("Boss damage preview: "+bossPane.StatusText);
        }
        await Open(System.IO.Path.Combine(dataRoot,"20_tricoro","data","graphic","test_effect_anime.ifs"));
        await AwaitState(() => animation is not null && !working && !rendering,"MP4 animation selection");
        var animationArgs = new Dictionary<string,object> { ["animation"] = animation!.Id };
        var animationContext = await Request<ExportContext>("export_context",animationArgs);
        using (var worker = new BackgroundCore(home,animationContext)) {
            await worker.Open();
            string target = System.IO.Path.Combine(testRoot,"animation-" + Guid.NewGuid() + ".mp4");
            _ = await worker.Request<ExportReply>("export",new() { ["kind"] = "mp4", ["animation"] = animation.Id,
                ["hidden_layers"] = animationContext.Hidden_layers, ["target"] = target, ["resolution"] = "480p", ["fps"] = 60 });
            using var native = new Windows.Media.Playback.MediaPlayer();
            native.Source = Windows.Media.Core.MediaSource.CreateFromUri(new Uri(target));
            await AwaitState(() => native.PlaybackSession.NaturalDuration.TotalSeconds > 0,"native animation MP4");
            string gif=System.IO.Path.ChangeExtension(target,".gif");
            _ = await worker.Request<ExportReply>("export",new(){["kind"]="gif",["animation"]=animation.Id,["target"]=gif,["resolution"]="480p"});
            if(!File.ReadAllBytes(gif).AsSpan(0,6).SequenceEqual("GIF89a"u8))throw new Exception("Animation GIF export failed");
            await Render(3); if (frame != 3) throw new Exception("Media worker affected interactive renderer");
        }
        await Open(System.IO.Path.Combine(game,"movie","19po.mp4"));
        await AwaitState(() => previewKind == "video" && !working,"media BGA");
        if (!PackageTitle.Text.Contains("Ascalon · Qrispy Joybox") || new EngineInfo("27+",null).Label != "27代+/SDVX6+")
            throw new Exception("Package song/composer label or engine group");
        if (!SongExportMenuItem.IsEnabled || !MP4ExportMenuItem.IsEnabled) throw new Exception("BGA media commands disabled");
        var context = await Request<ExportContext>("export_context");
        using var pane = new SongStudioPane(home,context,"gpu",InitializePicker,worker => mediaJob = worker);
        pane.Player.IsMuted = true;
        var dialog = new ContentDialog { XamlRoot = Root.XamlRoot, Title = "乐曲验证", Content = pane, CloseButtonText = "关闭" };
        dialog.Resources["ContentDialogMaxWidth"] = 760.0;
        mediaDialogOpen = true;
        var shown = dialog.ShowAsync();
        try {
            SmokeTrace("song studio initialize");
            await pane.Initialize(false);
            if (pane.Title != "Ascalon" || pane.StatusText != "就绪") throw new Exception("Song studio load: " + pane.StatusText);
            if (pane.VideoMode) throw new Exception("Song studio should default to audio");
            pane.BGAPathInput.Text = System.IO.Path.Combine(testRoot,"missing-bga.mp4");
            pane.LayerPathInput.Text = System.IO.Path.Combine(testRoot,"missing-layer.ifs");
            SmokeTrace("independent audio preview"); await pane.Preview();
            await AwaitState(() => pane.Player.PlaybackSession.NaturalDuration.TotalSeconds > 0,"song audio preview");
            if (pane.StatusText != "播放中" || pane.Player.PlaybackSession.NaturalVideoWidth != 0) throw new Exception("Audio preview used visual settings");
            string wav = System.IO.Path.Combine(testRoot,"song-" + Guid.NewGuid() + ".wav");
            await pane.Export(wav,false);
            if (!File.Exists(wav)) throw new Exception("Independent WAV export: " + pane.StatusText);
            pane.VideoMode = true;
            string manualBGA = System.IO.Path.Combine(testRoot,"manual-" + Guid.NewGuid() + ".mp4");
            string manualLayer = System.IO.Path.Combine(testRoot,"manual-" + Guid.NewGuid() + ".ifs");
            File.Copy(System.IO.Path.Combine(game,"movie","19po.mp4"),manualBGA);
            File.Copy(System.IO.Path.Combine(game,"graphic","20032.ifs"),manualLayer);
            pane.BGAPathInput.Text = manualBGA; pane.LayerPathInput.Text = manualLayer;
            SmokeTrace("manual video preview"); await pane.Preview(true);
            if (pane.LayerAnimations.SelectedItem is not LayerChoice { Id: -2, Name: "跟随谱面" } || pane.LayerAnimations.ItemsSource is not IEnumerable<LayerChoice> choices || !choices.Any(a => a.Id >= 0))
                throw new Exception("Unmapped Layer choices: " + pane.LayerAnimations.SelectedItem + ", source=" + pane.LayerAnimations.ItemsSource?.GetType().Name);
            if (pane.StatusText != "播放中") throw new Exception("Manual video preview: " + pane.StatusText);
            await AwaitState(() => pane.Player.PlaybackSession.NaturalDuration.TotalSeconds > 0,"song movie native preview");
            if (pane.StatusText != "播放中") throw new Exception("Song preview: " + pane.StatusText);
            string movie = System.IO.Path.Combine(testRoot,"song-" + Guid.NewGuid() + ".mp4");
            SmokeTrace("song studio MP4 export"); await pane.Export(movie,true);
            if (!File.Exists(movie)) throw new Exception("Song movie export: " + pane.StatusText);
            pane.OutputResolution.SelectedIndex = 2; pane.OutputFPS.SelectedIndex = 1;
            var pending = pane.Preview(true); await Task.Delay(5);
            SmokeTrace("song studio cancel");
            var watch = Stopwatch.StartNew(); pane.Cancel(); await pending; watch.Stop();
            if (pane.IsBusy || watch.Elapsed.TotalSeconds > 2) throw new Exception("Song job cancellation slow");
            SmokeTrace("song studio capture");
            // MediaPlayerElement uses a separate composition surface. Capture its
            // settings, while native playback is verified above through MediaPlayer.
            var image = System.IO.Path.Combine(testRoot,"song-studio.png"); File.WriteAllBytes(image,Array.Empty<byte>()); await CapturePreview(image,pane.SettingsPanel);
            return new() { ["preview_footer_layout"] = true, ["song_controls_opaque"] = true, ["title_search_audio_bga_layer"] = true, ["generic_bga_reverse_lookup"] = true,
                ["native_song_movie_preview"] = true, ["song_mp4_and_wav_export"] = true,
                ["native_animation_mp4_export"] = true, ["interactive_preview_preserved"] = true,
                ["audio_preview_and_export_independent"] = true, ["manual_bga_layer_paths"] = true,
                ["s3p_complete_keysounds_and_bga"] = true,
                ["unmapped_layer_follow_chart"] = true,
                ["complete_song_row_and_visual_checkboxes"] = true, ["export_player_removed"] = true,
                ["song_preview_language_switch_preserves_player"] = true,
                ["iidx_sdvx_bms_chart_preview"] = true, ["chart_seek_pause"] = true,
                ["cancellation_seconds"] = watch.Elapsed.TotalSeconds, ["screenshot"] = image };
        } finally { SmokeTrace("song studio close"); dialog.Hide(); await shown; mediaDialogOpen = false; }
    }
}
