using System.Globalization;

namespace IIDXResourceViewer;

// The launcher must choose a language before the resource bundle is extracted.
internal static class LanguagePreference
{
    internal static readonly string FilePath = Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
        "BEMANIResourceManager", "language.txt");

    internal static string Read()
    {
        string? code = Environment.GetEnvironmentVariable("BEMANI_LANGUAGE");
        if (code is null) {
            try { code = File.ReadAllText(FilePath).Trim(); }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
        }
        return (code ?? "").Split('-', '_')[0].ToLowerInvariant() switch {
            "zh" => "zh-Hans",
            "en" => "en",
            _ => CultureInfo.CurrentUICulture.TwoLetterISOLanguageName == "zh" ? "zh-Hans" : "en"
        };
    }
}
