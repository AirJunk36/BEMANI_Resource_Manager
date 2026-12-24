using System.IO.MemoryMappedFiles;
using System.Runtime.InteropServices.WindowsRuntime;
using System.Text.Json;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Media;
using Microsoft.UI.Xaml.Media.Imaging;
using Windows.Storage.Pickers;
using static IIDXResourceViewer.I18n;

namespace IIDXResourceViewer;

internal sealed partial class ChartPanel
{
    private sealed record MovieFrame(int Index, double Time, double Scene_time, double Lead, PreviewReply? Background,
        string? Token, string? Path, int Width, int Height, double Duration, int Frames, MovieFrame? Next);

    private readonly Button movieButton=new() {
        Content=new FontIcon { Glyph="\uE74E",FontSize=14 }, MinHeight=25,MinWidth=0,Padding=new(6,3,6,3)
    };
    private CancellationTokenSource? exportJob;
    private bool offline;
    private static int sizeIndex=1, fpsIndex;
    private static readonly int[] sizes=[480,720,1080];

    internal void EnableExport(Action<object> initializePicker, Func<string> name, Func<string,int,int,Task> export) {
        var fly=new Flyout();
        var error=new Flyout();
        movieButton.Flyout=fly;
        fly.Opening+=(_,_)=>{
            if (disposed || Timeline is not {} data) return;
            var box=new StackPanel { Spacing=10 };
            var resolution=new ComboBox { Header=Tr("分辨率"), HorizontalAlignment=HorizontalAlignment.Stretch,
                ItemsSource=sizes.Select(n=>{
                    int wide=n==480 ? 854 : n*16/9;
                    return data.Sdvx ? $"{n} × {wide}" : $"{wide} × {n}";
                }).ToArray(),SelectedIndex=sizeIndex };
            var fps=new ComboBox { Header=Tr("帧率"),ItemsSource=new[]{"60 fps","120 fps"},
                SelectedIndex=fpsIndex,HorizontalAlignment=HorizontalAlignment.Stretch };
            var save=new Button { Content=Tr("导出 MP4…"),HorizontalAlignment=HorizontalAlignment.Stretch };
            box.Children.Add(new TextBlock { Text=Tr("导出谱面预览"),FontSize=16 });
            box.Children.Add(resolution); box.Children.Add(fps);
            box.Children.Add(new TextBlock { Text=$"H.264 / AAC · {player.PlaybackSession.PlaybackRate:0.##}×" });
            box.Children.Add(save);
            fly.Content=box;
            save.Click+=async (_,_)=>{
                sizeIndex=Math.Max(0,resolution.SelectedIndex); fpsIndex=Math.Max(0,fps.SelectedIndex);
                fly.Hide();
                try {
                    if (Transitioning) PauseTransition(true);
                    player.Pause();
                    var picker=new FolderPicker();
                    picker.FileTypeFilter.Add("*"); initializePicker(picker);
                    var folder=await picker.PickSingleFolderAsync();
                    if (folder is not null && !disposed && Timeline==data)
                        await export(Path.Combine(folder.Path,name()+".mp4"),sizes[sizeIndex],fpsIndex==1 ? 120 : 60);
                } catch (Exception ex) {
                    if (!disposed) {
                        error.Content=new TextBlock { Text=Tr(ex.Message),TextWrapping=TextWrapping.Wrap,MaxWidth=280 };
                        error.ShowAt(movieButton);
                    }
                }
            };
        };
    }

    // Render the preview tree in a fixed viewport. WinUI needs an attached
    // element for RenderTargetBitmap, but the status UI is outside the target.
    internal async Task WriteMovie(Backend core, Dictionary<string,object> args,string target,
                                   int size,int fps,double rate,CancellationToken cancellation) {
        if (!IsLoaded || disposed || Timeline is not {} data || exportJob is not null)
            throw new InvalidOperationException("预览未生成");
        using var job=CancellationTokenSource.CreateLinkedTokenSource(cancellation);
        var token=job.Token;
        using var output=new ChartPanel(player,preferences:new(){[data.Layout]=Tuning.Snapshot()}) { offline=true };
        output.stage.Offline=true;
        output.portrait.Background=Background;
        var preview=new Viewbox { Child=output,Stretch=Stretch.Uniform,IsHitTestVisible=false };
        var cover=new Grid { Background=Background,Padding=new(6),RowSpacing=6 };
        cover.RowDefinitions.Add(new());
        cover.RowDefinitions.Add(new() { Height=GridLength.Auto });
        var bar=new Grid { ColumnSpacing=5 };
        bar.ColumnDefinitions.Add(new());
        bar.ColumnDefinitions.Add(new() { Width=GridLength.Auto });
        bar.ColumnDefinitions.Add(new() { Width=GridLength.Auto });
        var progress=new ProgressBar { Maximum=1,IsIndeterminate=true,VerticalAlignment=VerticalAlignment.Center };
        var percent=new TextBlock { VerticalAlignment=VerticalAlignment.Center };
        var cancel=new Button { Content=Tr("取消") };
        cancel.Click+=(_,_)=>{ cancel.IsEnabled=false; job.Cancel(); };
        bar.Children.Add(progress); SetColumn(percent,1); bar.Children.Add(percent);
        SetColumn(cancel,2); bar.Children.Add(cancel);
        cover.Children.Add(preview); SetRow(bar,1); cover.Children.Add(bar);
        SetColumnSpan(cover,2); SetRowSpan(cover,4);
        string? id=null;
        exportJob=job;
        try {
            output.Width=data.Sdvx ? 432 : 960;
            output.Height=(data.Sdvx ? 768 : 540)+34;
            Children.Add(cover);
            output.SetData(data,skinCore:core);
            cover.UpdateLayout();
            args["size"]=size; args["fps"]=fps; args["rate"]=rate;
            args["play_end"]=data.Play_end; args["target"]=target;
            if (data.Sdvx) args["stage"]=await output.stage.MovieOptions(data,output.Tuning,token);
            else {
                await output.IidxLoad.WaitAsync(token);
                if (args.ContainsKey("options") && output.iidx?.Video is { Length:>0 } video)
                    args["iidx_video"]=video.Length==1 ? video[0] : video;
            }
            token.ThrowIfCancellationRequested();
            var first=await core.Request<MovieFrame>("chart_movie_open",args);
            id=first.Token ?? throw new IOException("预览未生成");
            progress.IsIndeterminate=false;
            await output.RenderMovie(core,first,id,data,token,value=>{
                progress.Value=value; percent.Text=$"{value:P0}";
            });
            token.ThrowIfCancellationRequested();
            cancel.IsEnabled=false;
            await core.Request<ExportReply>("chart_movie_finish",new(){["token"]=id});
            id=null;
        } finally {
            if (id is not null && core.IsRunning) {
                try { await core.Request<JsonElement>("chart_movie_cancel",new(){["token"]=id}); }
                catch (Exception) { /* The core may already have closed the job. */ }
            }
            exportJob=null;
            preview.Child=null;
            Children.Remove(cover);
        }
    }

    private async Task RenderMovie(Backend core,MovieFrame start,string id,ChartTimeline data,
                                   CancellationToken token,Action<double> progress) {
        int w=start.Width,h=start.Height;
        if (start.Path is null || w is <=0 or >1920 || h is <=0 or >1920 || start.Frames<=0)
            throw new IOException("预览帧格式无效");
        double scale=h/(data.Sdvx ? 768d : 540d);
        Width=w/scale; Height=h/scale+34;
        UpdateLayout(); SizePortrait(); UpdateLayout();
        // Capture the outer viewport. WinUI includes the transformed
        // bounds of unclipped descendants when the clip is on the root.
        Children.Remove(portrait);
        var viewport=new Border { Child=portrait,Background=Background };
        SetRow(viewport,1); SetRowSpan(viewport,2);
        Children.Add(viewport);
        UpdateLayout();
        var target=new RenderTargetBitmap();
        byte[] pixels=new byte[w*h*4];
        using var stream=new FileStream(start.Path,FileMode.Open,FileAccess.ReadWrite,FileShare.ReadWrite|FileShare.Delete);
        if (stream.Length!=2L*pixels.Length) throw new IOException("预览帧缓存大小无效");
        using var file=MemoryMappedFile.CreateFromFile(stream,null,0,MemoryMappedFileAccess.ReadWrite,
            HandleInheritability.None,true);
        using var buffer=file.CreateViewAccessor();
        async Task Paint(MovieFrame frame,int index) {
            token.ThrowIfCancellationRequested();
            if (frame.Index!=index) throw new IOException("预览帧顺序错误");
            if (data.Sdvx) await stage.MovieFrame(frame.Scene_time,frame.Background,token);
            if (field.ActualWidth<20 || field.ActualHeight<8) throw new IOException(Tr("预览帧格式无效")+$" ({field.ActualWidth} × {field.ActualHeight})");
            DrawFrame(data,index==0,frame.Time,frame.Scene_time,frame.Lead,start.Duration,scale);
            portrait.UpdateLayout();
            // RenderAsync takes DIPs. Fractional DPI can add a trailing
            // row or column even when the requested video size is even.
            double dpi=XamlRoot.RasterizationScale;
            int dw=(int)Math.Ceiling(w/dpi), dh=(int)Math.Ceiling(h/dpi);
            await target.RenderAsync(viewport,dw,dh);
            if (target.PixelWidth<w || target.PixelHeight<h)
                await target.RenderAsync(viewport,dw+(target.PixelWidth<w ? 1 : 0),dh+(target.PixelHeight<h ? 1 : 0));
            var raw=await target.GetPixelsAsync();
            int stride=target.PixelWidth*4;
            int edge=(int)Math.Ceiling(dpi)+1;
            if (target.PixelWidth<w || target.PixelHeight<h || target.PixelWidth-w>edge || target.PixelHeight-h>edge ||
                raw.Length!=stride*target.PixelHeight)
                throw new IOException(Tr("预览帧格式无效")+$" (#{index} {target.PixelWidth} × {target.PixelHeight} / {w} × {h})");
            using (var src=raw.AsStream()) {
                if (stride==4*w) src.ReadExactly(pixels);
                else for (int y=0;y<h;y++) {
                    src.Position=y*stride;
                    src.ReadExactly(pixels,y*w*4,w*4);
                }
            }
            buffer.WriteArray((index%2)*pixels.Length,pixels,0,pixels.Length);
        }

        await Paint(start,0);
        var frame=start.Next;
        var args=new Dictionary<string,object> { ["token"]=id };
        for (int index=1;index<start.Frames;index++) {
            token.ThrowIfCancellationRequested();
            if (frame is null) throw new IOException("预览帧顺序错误");
            // Prepare the next background while WinUI draws in the other slot.
            args["index"]=index-1;
            var pending=core.Request<MovieFrame>("chart_movie_frame",args);
            await Task.WhenAll(pending,Paint(frame,index));
            frame=await pending;
            if (index%10==0) progress((double)index/start.Frames);
        }
        args["index"]=start.Frames-1;
        await core.Request<MovieFrame>("chart_movie_frame",args);
        progress(1);
    }
}

internal sealed partial class SdvxStage
{
    internal bool Offline { get; set; }
    private Task skinLoad=Task.CompletedTask,profileLoad=Task.CompletedTask,deckLoad=Task.CompletedTask;

    private static async Task OpenDeck(BitmapImage image,string path) {
        using var input=File.OpenRead(path);
        using var stream=input.AsRandomAccessStream();
        await image.SetSourceAsync(stream);
    }

    internal async Task<Dictionary<string,object>> MovieOptions(ChartTimeline data,ChartTuning tuning,CancellationToken token) {
        var options=new Dictionary<string,object> { ["version"]=theme?.Id ?? 0 };
        if (catalog is null) return options;
        await Task.WhenAll(skinLoad,loadHud,profileLoad).WaitAsync(token);
        await Task.WhenAll(loadRun,deckLoad).WaitAsync(token);
        options["audio"]=catalog.Audio; options["chart"]=catalog.Chart;
        options["background"]=scene; options["model"]=actor;
        options["visuals"]=visuals; options["actor_scale"]=actorScale; options["actor_offset"]=actorOffset;
        options["ready"]=tuning.Display.Ready && layout?.Ready_seconds>0;
        if (tuning.Display.Ending && layout?.End_seconds>0) {
            options["result"]=EndingResult(data,tuning,data.Play_end>0 ? data.Play_end : double.MaxValue);
            options["crew"]=ActiveCrew;
        }
        return options;
    }

    internal async Task MovieFrame(double time,PreviewReply? art,CancellationToken token) {
        if (art is not null) {
            SetArt(art);
            HasArt=true;
        }
        if (catalog?.Deck_events.Length>0) {
            wanted=time;
            string? prior=deckName;
            UpdateDeck();
            if (prior!=deckName) { await deckLoad.WaitAsync(token); changed(); }
        }
    }
}

internal sealed partial class SongStudioPane
{
    private string ChartMovieName() =>
        ExportName(Path.GetFileNameWithoutExtension(songPath)+"_"+(charts.SelectedItem as SongChart)?.Name+"_chart","chart",context.Modified);

    internal Task ExportChart(string target,int size,int fps) => Run("正在导出 MP4…",async token=>{
        if (chartPanel is not { Timeline:{} data } panel) throw new IOException("预览未生成");
        Pause();
        var worker=await Connect(token);
        var args=Arguments();
        args["context_path"]=context.Context_path;
        if (VideoMode && !data.Sdvx) args["options"]=await VideoOptions(worker);
        try {
            await panel.WriteMovie(worker.Backend,args,target,size,fps,AudioRates.Selected(AudioRate!),token);
            status.Text=Tr("已导出："+target);
        } catch (OperationCanceledException) { if (!disposed) status.Text=Tr("已取消"); }
    });
}

internal sealed partial class BmsChartPreview
{
    private string source="";
    internal string StatusText => status.Text;
    internal async Task ExportChart(string target,int size,int fps) {
        if (worker is null || disposed) return;
        player.Pause();
        status.Visibility=Visibility.Visible;
        status.Text=Tr("正在导出 MP4…");
        try {
            await Chart.WriteMovie(worker,new(){["bms_source"]=source},target,size,fps,AudioRates.Selected(Chart.AudioRate!),CancellationToken.None);
            status.Text=Tr("已导出："+target);
        } catch (OperationCanceledException) { if (!disposed) status.Text=Tr("已取消"); }
          catch (Exception ex) { if (!disposed) status.Text=Tr(ex.Message); }
    }
}
