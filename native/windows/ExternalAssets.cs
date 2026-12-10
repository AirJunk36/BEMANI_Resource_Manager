using System.Text.Json.Serialization;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using static IIDXResourceViewer.I18n;

namespace IIDXResourceViewer;

public sealed record ExternalAssetSettings(
    [property: JsonPropertyName("mode")] string Mode, [property: JsonPropertyName("paths")] List<string> Paths)
{
    [JsonIgnore]
    public string ModeTitle => Mode switch { "manual" => "自选", "off" => "关闭补齐", _ => "自动" };
}

public sealed record ExternalAssetCandidate(string Path, string Relative, List<string> Matches);
public sealed record ExternalAssetCatalog(List<string> Paths, List<ExternalAssetCandidate> Candidates);
public sealed record ExternalAssetUpdate(ExternalAssetSettings External_assets, List<AnimationItem> Animations);

public sealed partial class MainWindow
{
    private void RefreshExternalAssetMenu()
    {
        var settings = package?.External_assets;
        ExternalAssetsMenu.Visibility = settings is not null && animation is not null ? Visibility.Visible : Visibility.Collapsed;
        ExternalAssetsMenu.IsEnabled = !working;
        if (settings is not null) ExternalAssetsMenu.Content = Tr($"外部素材 · {settings.ModeTitle}");
    }

    private async void ExternalAssetsAuto_Click(object sender, RoutedEventArgs e) => await SetExternalAssets("auto", []);
    private async void ExternalAssetsOff_Click(object sender, RoutedEventArgs e) => await SetExternalAssets("off", []);

    private async void ExternalAssetsManual_Click(object sender, RoutedEventArgs e)
    {
        if (working || package?.External_assets is null || animation is null || mediaDialogOpen) return;
        Pause();
        Busy(true, "正在查找外部素材…");
        ExternalAssetCatalog catalog;
        try { catalog = await Request<ExternalAssetCatalog>("external_assets"); }
        catch (Exception ex) { ShowError(ex); return; }
        finally { Busy(false); }

        var offered = catalog.Candidates.Select(candidate => candidate.Path).ToHashSet();
        var selected = catalog.Paths.Where(offered.Contains).ToList();
        var rows = new StackPanel { Spacing = 4 };
        var dialog = new ContentDialog {
            XamlRoot = Root.XamlRoot, RequestedTheme = Root.RequestedTheme,
            Title = Tr("自选外部素材"), PrimaryButtonText = Tr("应用"), CloseButtonText = Tr("取消"),
            IsPrimaryButtonEnabled = selected.Count != 0
        };
        foreach (var candidate in catalog.Candidates) {
            var labels = new StackPanel();
            labels.Children.Add(new TextBlock { Text = candidate.Relative, Tag = "data", TextWrapping = TextWrapping.Wrap });
            labels.Children.Add(new TextBlock {
                Text = string.Join(" · ", candidate.Matches.Take(3)), Tag = "data", FontSize = 12,
                Opacity = .7, TextTrimming = TextTrimming.CharacterEllipsis
            });
            var box = new CheckBox { Content = labels, IsChecked = selected.Contains(candidate.Path) };
            ToolTipService.SetToolTip(box, string.Join("\n", candidate.Matches));
            box.Checked += (_, _) => { selected.Add(candidate.Path); dialog.IsPrimaryButtonEnabled = true; };
            box.Unchecked += (_, _) => {
                selected.Remove(candidate.Path);
                dialog.IsPrimaryButtonEnabled = selected.Count != 0;
            };
            rows.Children.Add(box);
        }
        var body = new StackPanel { Spacing = 8 };
        if (catalog.Candidates.Count == 0) {
            body.Children.Add(new TextBlock { Text = Tr("未找到匹配的外部素材") });
            dialog.PrimaryButtonText = "";
        } else {
            body.Children.Add(new ScrollViewer { Content = rows, MaxHeight = 320 });
            body.Children.Add(new TextBlock { Text = Tr("按勾选顺序匹配外部素材。"), FontSize = 12, Opacity = .7 });
        }
        dialog.Content = body;
        mediaDialogOpen = true;
        ContentDialogResult result;
        try { result = await dialog.ShowAsync(); }
        catch (Exception ex) { ShowError(ex); return; }
        finally { mediaDialogOpen = false; }
        if (result == ContentDialogResult.Primary) await SetExternalAssets("manual", selected);
    }

    private async Task SetExternalAssets(string mode, List<string> paths)
    {
        if (working || package?.External_assets is not { } settings || animation is null ||
            settings.Mode == mode && settings.Paths.SequenceEqual(paths)) return;
        Pause();
        var current = package!;
        int id = animation.Id, token = ++generation;
        rendering = false; pendingFrame = null; pickToken = null;
        Busy(true);
        try {
            var reply = await Request<ExternalAssetUpdate>("set_external_assets",
                new() { ["external_assets"] = new ExternalAssetSettings(mode, paths) });
            if (token != generation || package != current) return;
            package = current with { External_assets = reply.External_assets, Animations = reply.Animations };
            var animations = reply.Animations.ToDictionary(a => a.Id);
            animation = animations[id];
            contents = contents.Select(item => item.Type == "animation"
                ? item with { Subtitle = $"动画 · {animations[item.Index].Length} 帧" }
                : item).ToList();
            localizing = true;
            try {
                FilterContents();
                ContentsList.SelectedItem = contents.FirstOrDefault(item => item.Type == "animation" && item.Index == id);
            } finally { localizing = false; }
            ClearLayerSelection(); layerReport = null; layerRows.Clear(); FilterLayers();
            await Render(frame);
            if (InspectorTabs.SelectedItem == LayerTab) await RefreshLayers();
        } catch (Exception ex) { if (token == generation) ShowError(ex); }
        finally { Busy(false); }
    }
}
