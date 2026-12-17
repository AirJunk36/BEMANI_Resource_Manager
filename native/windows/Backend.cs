using static IIDXResourceViewer.I18n;
using System.Collections.Concurrent;
using System.Diagnostics;
using System.Text;
using System.Text.Json;

namespace IIDXResourceViewer;

public sealed class Backend : IDisposable
{
    private readonly Process process;
    private readonly ConcurrentDictionary<int, TaskCompletionSource<JsonElement>> pending = new();
    private readonly SemaphoreSlim writer = new(1, 1);
    private readonly string cache;
    private readonly Task logTask;
    private readonly Task readTask;
    private int serial;
    private int disposed;
    private readonly bool background;
    private static readonly ConcurrentDictionary<Task, byte> cleanupTasks = new();
    public static readonly JsonSerializerOptions JsonOptions = new() { PropertyNameCaseInsensitive = true };
    public string LogPath => Path.Combine(cache, "backend.log");

    public bool IsRunning => disposed == 0 && !process.HasExited;

    public Backend(string home, bool background = false)
    {
        this.background = background;
        cache = Path.Combine(Path.GetTempPath(), "iidx-winui-" + Guid.NewGuid());
        Directory.CreateDirectory(cache);
        var python = Path.Combine(home, ".venv", "Scripts", "python.exe");
        if (!File.Exists(python)) throw new InvalidOperationException("请先运行 start_windows.bat，安装解析核心。");
        var start = new ProcessStartInfo(python) {
            WorkingDirectory = home, UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardInput = true, RedirectStandardOutput = true, RedirectStandardError = true,
            StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8, StandardInputEncoding = new UTF8Encoding(false)
        };
        start.ArgumentList.Add(Path.Combine(home, "backend.py"));
        start.ArgumentList.Add("--cache"); start.ArgumentList.Add(cache);
        start.Environment["QT_QPA_PLATFORM"] = "offscreen";
        start.Environment["PYTHONIOENCODING"] = "utf-8";
        start.Environment["PYTHONUNBUFFERED"] = "1";
        process = Process.Start(start) ?? throw new InvalidOperationException("解析核心启动失败");
        readTask = Task.Run(ReadResponses);
        logTask = Task.Run(async () => {
            await using var log = new StreamWriter(LogPath, false, Encoding.UTF8);
            while (await process.StandardError.ReadLineAsync() is string line) {
                await log.WriteLineAsync(line); await log.FlushAsync();
            }
        });
    }

    private async Task ReadResponses()
    {
        try {
            while (await process.StandardOutput.ReadLineAsync() is string line) {
                using var doc = JsonDocument.Parse(line);
                var root = doc.RootElement;
                if (!pending.TryRemove(root.GetProperty("id").GetInt32(), out var completion)) continue;
                if (root.GetProperty("ok").GetBoolean()) completion.SetResult(root.GetProperty("result").Clone());
                else completion.SetException(new InvalidOperationException(root.GetProperty("error").GetString()));
            }
            throw new IOException("解析核心已退出，请检查临时目录中的 backend.log。");
        } catch (Exception ex) {
            foreach (var id in pending.Keys) if (pending.TryRemove(id, out var completion)) completion.TrySetException(ex);
        }
    }

    public async Task<T> Request<T>(string method, Dictionary<string, object>? args = null)
    {
        if (!IsRunning) throw new IOException("解析核心已退出");
        int id = Interlocked.Increment(ref serial);
        args = args is null ? new() : new(args);
        args["id"] = id; args["method"] = method;
        var completion = new TaskCompletionSource<JsonElement>(TaskCreationOptions.RunContinuationsAsynchronously);
        pending[id] = completion;
        await writer.WaitAsync().ConfigureAwait(false);
        try {
            await process.StandardInput.WriteLineAsync(JsonSerializer.Serialize(args)).ConfigureAwait(false);
            await process.StandardInput.FlushAsync().ConfigureAwait(false);
        } catch {
            pending.TryRemove(id, out _); throw;
        } finally { writer.Release(); }
        var reply = await completion.Task.ConfigureAwait(false);
        return reply.Deserialize<T>(JsonOptions) ?? throw new IOException("解析核心返回了无效数据");
    }

    public void Dispose()
    {
        if (Interlocked.Exchange(ref disposed, 1) != 0) return;
        foreach (var id in pending.Keys)
            if (pending.TryRemove(id,out var completion)) completion.TrySetException(new OperationCanceledException("已取消"));
        if (background) {
            var cleanup = Task.Run(Cleanup); cleanupTasks[cleanup] = 0;
            _ = cleanup.ContinueWith(done => cleanupTasks.TryRemove(done,out _),TaskScheduler.Default);
        } else Cleanup();
    }

    public static void FinishCleanup()
    {
        try { Task.WaitAll(cleanupTasks.Keys.ToArray(),3000); } catch { }
    }

    private void Cleanup()
    {
        try {
            if (background && !process.HasExited) process.Kill(true);
            else {
                process.StandardInput.Close();
                if (!process.WaitForExit(1000)) process.Kill(true);
            }
            process.WaitForExit();
            Task.WaitAll(new[] { readTask, logTask }, 2000);
            process.Dispose();
            Directory.Delete(cache, true);
        } catch { /* The OS can keep a native media stream open during window teardown. */ }
    }
}

public sealed record FileEntry(string Path, string Relative, string Name, string Version, string Kind, long Size, string? Song_title = null)
{
    public string DirectoryLabel {
        get {
            var directory = System.IO.Path.GetDirectoryName(Relative);
            return string.IsNullOrEmpty(directory) ? System.IO.Path.GetDirectoryName(Path) ?? Relative : directory.Replace('/','\\');
        }
    }
    private static class Icons {
        public static readonly Microsoft.UI.Xaml.Media.SolidColorBrush Audio=new(Windows.UI.Color.FromArgb(255,45,139,235));
        public static readonly Microsoft.UI.Xaml.Media.SolidColorBrush Video=new(Windows.UI.Color.FromArgb(255,14,162,141));
        public static readonly Microsoft.UI.Xaml.Media.SolidColorBrush Art=new(Windows.UI.Color.FromArgb(255,144,105,210));
    }
    public Microsoft.UI.Xaml.Media.Brush KindColor => Kind switch { "音频类文件"=>Icons.Audio,"BGA"=>Icons.Video,_=>Icons.Art };
    public string KindLabel => Tr(Kind);
    public string KindGlyph => Kind switch { "音频类文件" => "\uE8D6", "BGA" => "\uE8B2", _ => "\uE91B" };
    public string SizeLabel => Size switch {
        < 1024 => $"{Size} B",
        < 1024 * 1024 => $"{Size / 1024d:0.#} KB",
        < 1024 * 1024 * 1024 => $"{Size / 1048576d:0.#} MB",
        _ => $"{Size / 1073741824d:0.##} GB"
    };
}
public sealed record ScanReply(string Root, List<FileEntry> Files);
public sealed record AnimationItem(int Id, string Name, int Length, double Fps, int Width, int Height, List<string> Warnings, string? Name_label = null)
{
    public string DisplayName => LabeledName(Name,Name_label);
}
public sealed record AssetItem(int Id, string Name, string Kind, long Size, string Details, bool Replaceable = false);
public sealed record PackageInfo(string Path, List<AssetItem> Assets, List<AnimationItem> Animations, List<string> Warnings,
    bool Modified = false, int Change_count = 0, bool Can_undo = false, string? Selected_asset = null, string? Edit_notice = null, EngineInfo? Engine = null, string? Format = null, bool Song_preview = false,
    string? Song_title = null, string? Song_artist = null, bool Sdvx_song = false,
    ExternalAssetSettings? External_assets = null)
{
    public string DisplayTitle { get { string title=string.Join(" · ",new[] {System.IO.Path.GetFileName(Path),Song_title,Song_artist}.Where(s=>!string.IsNullOrWhiteSpace(s)));return Modified?I18n.ExportName(title,"resource",true):title; } }
}
public sealed record GameLibraryInfo(string Path, string Architecture, string? Version);
public sealed record EngineInfo(string Family, GameLibraryInfo? Library)
{
    public string Label => Family is "Live2D" or "27+" ? "27代+/SDVX6+" : Family == "AP2" ? "通用动画" : $"{Family.Replace("-", "–")} 代";
    public string Detail => Library is null ? "按格式和目录识别" : $"{System.IO.Path.GetFileName(Library.Path)} · {Library.Architecture}";
}
public sealed record PreviewReply(string Kind, string? Path, int? Frame, string? Text, List<string>? Warnings, List<AssetItem>? Assets, PackageInfo? Package,
    int? Width = null, int? Height = null, int? Stride = null, long? Offset = null, string? Pixel_format = null, RendererInfo? Renderer = null, string? Audio_path = null,
    double? Clip_seconds = null, double? Clip_fps = null, double? Clip_visual = null, PreviewReply? Foreground = null);
public sealed record RendererInfo(bool Hardware, string? Api, string? Device, string? Reason);
public sealed record ExportReply(string Path);
public sealed record AudioExportInfo(string Name);
public sealed record ContentItem(string Name, string Subtitle, string Type, int Index, string Group = "", bool IsHeader = false, bool Expanded = true, string? NameLabel = null)
{
    public string DisplayName=>IsHeader ? Tr(Group)+Name[Name.LastIndexOf(" · ",StringComparison.Ordinal)..] : Type is "song" or "songDetails" ? Tr(Name) : LabeledName(Name,NameLabel);
    public string DisplaySubtitle=>Type=="asset"&&Subtitle.Contains(" · ") ? string.Join(" · ",Subtitle.Split(" · ",2).Select(Tr)) : Tr(Subtitle);
    public string HeaderGlyph => Expanded ? "\uE70D" : "\uE76C";
    public Microsoft.UI.Xaml.Visibility HeaderVisibility => IsHeader ? Microsoft.UI.Xaml.Visibility.Visible : Microsoft.UI.Xaml.Visibility.Collapsed;
}
