using System.Globalization;
using static IIDXResourceViewer.I18n;

namespace IIDXResourceViewer;

internal readonly record struct SdvxWeights(double SCritical,double Critical,double Near,double Error)
{
    internal static readonly SdvxWeights Default=new(25,25,25,25);
    internal double Sum => SCritical+Critical+Near+Error;
    internal double[] Values => [SCritical,Critical,Near,Error];
    internal SdvxWeights With(int index,double value) {
        if (!double.IsFinite(value) || value<0 || value>100) return this;
        var updated=index switch {
            0=>this with { SCritical=value }, 1=>this with { Critical=value },
            2=>this with { Near=value }, _=>this with { Error=value }
        };
        return updated.Sum>0 ? updated : this;
    }
    internal string Save() => string.Join("/",Values.Select(v=>v.ToString(CultureInfo.InvariantCulture)));
    internal static SdvxWeights Parse(string raw) {
        var parts=raw.Split('/');
        if (parts.Length!=4) return Default;
        var numbers=new double[4];
        for (int i=0;i<4;i++)
            if (!double.TryParse(parts[i],NumberStyles.Float,CultureInfo.InvariantCulture,out numbers[i]) ||
                !double.IsFinite(numbers[i]) || numbers[i] is <0 or >100) return Default;
        return numbers.Sum()>0 ? new(numbers[0],numbers[1],numbers[2],numbers[3]) : Default;
    }
}

// Display-only changes such as the scoreboard layout never change the run.
internal readonly record struct SdvxRunKey(string Chart,string Mode,SdvxWeights Weights,string Gauge,bool Ars,int Seed)
{
    internal bool CanMiss => Mode is "clear" or "crash" || (Mode=="custom" && Weights.Error>0);
    internal Dictionary<string,object> Arguments() => new() {
        ["mode"]=Mode,["weights"]=Weights.Values,["seed"]=Seed,["gauge"]=Gauge,["ars"]=Ars
    };
    private static readonly string[] modes=["near","critical","scritical","uc","puc","spuc","clear","crash","custom"];
    internal static SdvxRunKey For(string chart,SdvxDisplay settings,int seed,string[] rates) {
        string mode=modes[settings.Judgment==3 ? 3+settings.RandomMode : settings.Judgment];
        string gauge=rates.Length==0 ? settings.Gauge : SdvxRate.Resolve(settings.Gauge,rates);
        if (gauge=="") gauge="effective";
        if (gauge=="variative") gauge+="_"+settings.Rank.ToString(CultureInfo.InvariantCulture);
        return new(chart,mode,mode=="custom" ? settings.Weights : SdvxWeights.Default,gauge,
                   settings.Ars && SdvxRate.SupportsArs(gauge),seed);
    }
}

// A run is a seekable, immutable timeline. The frame at a note's start controls
// its entire hit animation, even after other lanes have received new judgements.
internal sealed record SdvxRun(double[][] Frames,string Result,int Max_ex,double[][]? Misses=null,double[][]? Timing=null)
{
    internal bool Missed(int lane,double time) => Misses is {} edges && (uint)lane<edges.Length &&
        (ChartTrack.LowerBound(edges[lane],time+1e-7)&1)!=0;
    private int After(double time) {
        int low=0,high=Frames.Length;
        while (low<high) {
            int mid=(low+high)/2;
            if (Frames[mid][0]<=time) low=mid+1; else high=mid;
        }
        return low;
    }
    internal double[]? At(double time) {
        int i=After(time);
        return i==0 ? null : Frames[i-1];
    }
    internal double Gauge(double time,double initial) {
        int end=After(time);
        if (end==0) return initial;
        int start=After(time-.12);
        double value=start>0 ? Frames[start-1][5] : initial;
        for (int i=start;i<end;i++) {
            double before=i>0 ? Frames[i-1][5] : initial;
            double age=Math.Clamp((time-Frames[i][0])/.12,0,1);
            double eased=age*age*(3-2*age);
            value+=(Frames[i][5]-before)*eased;
        }
        return Math.Clamp(value,0,100);
    }
    internal double[]? Feedback(double time,int threshold,double duration) {
        if (threshold<=0 || Timing is not {} timing) return null;
        int low=0,high=timing.Length;
        while (low<high) {
            int mid=(low+high)/2;
            if (timing[mid][0]<=time) low=mid+1; else high=mid;
        }
        while (low>0 && time-timing[low-1][0]<duration) {
            var hit=timing[--low];
            if (hit[2]!=0 && hit[1]>=threshold) return hit;
        }
        return null;
    }
    internal int Grade(double at,int lane) {
        if (Missed(lane,at)) return 3;
        for (int i=After(at+.00001)-1;i>=0 && Frames[i][0]>=at-.00001;i--)
            if ((int)Frames[i][8]==lane) return (int)Frames[i][1];
        return -1;
    }
}

internal sealed partial class SdvxStage
{
    private readonly SemaphoreSlim runGate=new(1,1);
    private SdvxRunKey? runKey;
    private CancellationTokenSource? runSource;
    private Task loadRun=Task.CompletedTask;
    private SdvxRun? run;
    internal SdvxRun? Run => run;

    private void ClearRun() {
        runSource?.Cancel();
        runSource=null; runKey=null; run=null;
        loadRun=Task.CompletedTask;
    }
    internal void ConfigureRun(ChartTimeline data,ChartTuning tuning,Backend? core) {
        string? chart=data.Stage?.Chart;
        if (string.IsNullOrWhiteSpace(chart)) chart=data.Vox;
        if (core is null || string.IsNullOrWhiteSpace(chart)) return;
        var key=SdvxRunKey.For(chart,tuning.Display,tuning.RunSeed,Rates);
        if (key==runKey) return;
        ClearRun();
        runKey=key;
        runSource=new CancellationTokenSource();
        loadRun=ReadRun(core,key,runSource);
    }
    private async Task ReadRun(Backend core,SdvxRunKey key,CancellationTokenSource source) {
        try {
            var token=source.Token;
            await Task.Delay(65,token);
            await runGate.WaitAsync(token);
            try {
                var args=key.Arguments();
                args["chart"]=key.Chart;
                var next=await core.Request<SdvxRun>("sdvx_run",args);
                token.ThrowIfCancellationRequested();
                if (next.Frames.Length>0 && next.Frames[0].Length>=9) run=next;
            } finally { runGate.Release(); }
            changed();
        } catch (OperationCanceledException) { }
          catch (Exception error) { if (!source.IsCancellationRequested) Report(Tr(error.Message)); }
        finally {
            if (runSource==source) runSource=null;
            source.Dispose();
        }
    }
}
