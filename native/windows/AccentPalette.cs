using System.Globalization;
using Microsoft.UI.Dispatching;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Media;
using Windows.UI;
using Windows.UI.ViewManagement;

namespace IIDXResourceViewer;

public sealed record AccentOption(string Id, string Name, string? Hex = null)
{
    public string DisplayName => I18n.Tr(Name);
    public SolidColorBrush? Swatch => Hex is null ? null : new(AccentPalette.Parse(Hex, Microsoft.UI.Colors.Transparent));
}

internal sealed class AccentPalette
{
    public static readonly AccentOption System = new("system", "跟随系统");
    public static readonly AccentOption Custom = new("custom", "自定义");
    public static readonly AccentOption[] Options = [
        System,
        new("lime", "青柠", "#A4C400"), new("green", "草绿", "#60A917"), new("emerald", "翡翠绿", "#008A00"),
        new("teal", "蓝绿", "#00ABA9"), new("cyan", "青蓝", "#1BA1E2"), new("cobalt", "钴蓝", "#0050EF"),
        new("indigo", "靛蓝", "#6A00FF"), new("violet", "紫罗兰", "#AA00FF"),
        new("magenta", "洋红", "#D80073"), new("red", "朱红", "#E51400"),
        new("orange", "橙色", "#FA6800"), new("amber", "琥珀", "#F0A30A"),
        Custom
    ];

    private static readonly string Preference = Path.Combine(Environment.GetFolderPath(
        Environment.SpecialFolder.LocalApplicationData), "BEMANIResourceManager", "accent.txt");
    private readonly UISettings system = new();
    private readonly AccessibilitySettings accessibility = new();
    private readonly SolidColorBrush fill = new();
    private readonly SolidColorBrush hover = new() { Opacity = .90 };
    private readonly SolidColorBrush pressed = new() { Opacity = .80 };
    private readonly SolidColorBrush text = new();
    private readonly SolidColorBrush onAccent = new();
    private bool dark;
    public AccentOption Selected { get; private set; } = System;
    public Color CustomColor { get; private set; }

    public AccentPalette(ResourceDictionary resources)
    {
        CustomColor = system.GetColorValue(UIColorType.Accent);
        try {
            var lines = File.ReadAllLines(Preference);
            Selected = Options.FirstOrDefault(option => option.Id == lines.FirstOrDefault()) ?? System;
            CustomColor = Parse(lines.Skip(1).FirstOrDefault(), CustomColor);
        } catch (IOException) { }
        catch (UnauthorizedAccessException) { }
        Add(resources, fill, "MetroAccentBrush", "AccentFillColorDefaultBrush", "AccentButtonBackground",
            "ListViewItemSelectionIndicatorBrush", "SliderTrackValueFill", "SliderThumbBackground", "CheckBoxCheckBackgroundFillChecked");
        Add(resources, hover, "AccentFillColorSecondaryBrush", "AccentButtonBackgroundPointerOver",
            "SliderTrackValueFillPointerOver", "SliderThumbBackgroundPointerOver", "CheckBoxCheckBackgroundFillCheckedPointerOver");
        Add(resources, pressed, "AccentFillColorTertiaryBrush", "AccentButtonBackgroundPressed",
            "SliderTrackValueFillPressed", "SliderThumbBackgroundPressed", "CheckBoxCheckBackgroundFillCheckedPressed");
        Add(resources, text, "AccentTextFillColorPrimaryBrush", "AccentTextFillColorSecondaryBrush");
        Add(resources, onAccent, "MetroOnAccentBrush", "TextOnAccentFillColorPrimaryBrush", "AccentButtonForeground",
            "AccentButtonForegroundPointerOver", "AccentButtonForegroundPressed", "CheckBoxCheckGlyphForegroundChecked",
            "CheckBoxCheckGlyphForegroundCheckedPointerOver", "CheckBoxCheckGlyphForegroundCheckedPressed");
        Update();
        var dispatcher = DispatcherQueue.GetForCurrentThread();
        system.ColorValuesChanged += (_, _) => dispatcher.TryEnqueue(Update);
    }

    public void Select(AccentOption option, Color? customColor = null, bool persist = true)
    {
        Selected = option;
        if (customColor is Color color) CustomColor = Color.FromArgb(255, color.R, color.G, color.B);
        Update();
        if (!persist) return;
        try {
            Directory.CreateDirectory(Path.GetDirectoryName(Preference)!);
            File.WriteAllLines(Preference, [option.Id, $"#{CustomColor.R:X2}{CustomColor.G:X2}{CustomColor.B:X2}"]);
        } catch (IOException) { }
        catch (UnauthorizedAccessException) { }
    }

    public void UseTheme(ElementTheme theme)
    {
        dark = theme == ElementTheme.Dark;
        Update();
    }

    private void Update()
    {
        bool highContrast = accessibility.HighContrast;
        var backdrop = dark ? Microsoft.UI.Colors.Black : Microsoft.UI.Colors.White;
        var highlight = highContrast ? system.GetColorValue(UIColorType.Foreground) : Selected == System
            ? system.GetColorValue(dark ? UIColorType.AccentLight2 : UIColorType.AccentDark1)
            : ForContrast(Parse(Selected.Hex, CustomColor), backdrop, 3);
        fill.Color = hover.Color = pressed.Color = highlight;
        text.Color = highContrast ? highlight : ForContrast(highlight, backdrop, 4.5);
        onAccent.Color = highContrast ? system.GetColorValue(UIColorType.Background) :
            Luminance(highlight) > .179 ? Microsoft.UI.Colors.Black : Microsoft.UI.Colors.White;
    }

    private static void Add(ResourceDictionary resources, SolidColorBrush brush, params string[] keys)
    {
        foreach (string key in keys) resources[key] = brush;
    }

    private static Color ForContrast(Color color, Color backdrop, double minimum)
    {
        var background = Luminance(backdrop);
        var target = background < .5 ? 255 : 0;
        while (true) {
            double luminance = Luminance(color);
            if ((Math.Max(luminance, background) + .05) / (Math.Min(luminance, background) + .05) >= minimum) return color;
            byte Move(byte channel) => (byte)Math.Round(channel + (target - channel) * .25);
            color = Color.FromArgb(255, Move(color.R), Move(color.G), Move(color.B));
        }
    }

    private static double Luminance(Color color)
    {
        static double Linear(byte value) {
            double srgb = value / 255.0;
            return srgb <= .04045 ? srgb / 12.92 : Math.Pow((srgb + .055) / 1.055, 2.4);
        }
        return .2126 * Linear(color.R) + .7152 * Linear(color.G) + .0722 * Linear(color.B);
    }

    internal static Color Parse(string? hex, Color fallback) =>
        hex is { Length: 7 } && hex[0] == '#' && uint.TryParse(hex.AsSpan(1), NumberStyles.HexNumber,
            CultureInfo.InvariantCulture, out var rgb)
        ? Color.FromArgb(255, (byte)(rgb >> 16), (byte)(rgb >> 8), (byte)rgb) : fallback;
}
