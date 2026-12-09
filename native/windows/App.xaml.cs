using Microsoft.UI.Xaml;

namespace IIDXResourceViewer;

public partial class App : Application
{
    private MainWindow? window;
    internal AccentPalette Accent { get; private set; } = null!;
    public App()
    {
        InitializeComponent();
        UnhandledException += (_, error) => RecordError(error.Exception);
    }
    protected override void OnLaunched(LaunchActivatedEventArgs args)
    {
        try {
            Accent = new AccentPalette(Resources);
            window = new MainWindow();
            window.Activate();
        } catch (Exception error) {
            RecordError(error);
            throw;
        }
        var readyName = Environment.GetEnvironmentVariable("BEMANI_LAUNCH_READY");
        if (!string.IsNullOrEmpty(readyName)) {
            try { using var ready = EventWaitHandle.OpenExisting(readyName); ready.Set(); }
            catch (WaitHandleCannotBeOpenedException) { }
        }
    }

    private static void RecordError(Exception error)
    {
        var report = Environment.GetEnvironmentVariable("IIDX_TEST_REPORT_DIR");
        if (string.IsNullOrEmpty(report)) return;
        Directory.CreateDirectory(report);
        File.AppendAllText(Path.Combine(report, "native-error.log"), error + Environment.NewLine);
    }
}
