using Microsoft.UI.Xaml.Automation;
using System.Runtime.CompilerServices;
using System.Text.Json;
using System.Text.RegularExpressions;
using Microsoft.UI.Xaml;
using Microsoft.UI.Xaml.Controls;
using Microsoft.UI.Xaml.Controls.Primitives;
using Microsoft.UI.Xaml.Data;
using Microsoft.UI.Xaml.Markup;
using Microsoft.UI.Xaml.Media;

namespace IIDXResourceViewer;

public static class I18n
{
    public static string ExportName(string title,string fallback="asset",bool replaced=false) {
        if(Values.TryGetValue(title,out var english))title=english;
        string name=Regex.Replace(new string(title.Normalize(System.Text.NormalizationForm.FormD).Where(c=>c<=127).ToArray()),@"[^A-Za-z0-9._ -]+","_").Trim('.',' ','_');
        if(name.Length==0)name=fallback.All(c=>c<=127)?fallback:"asset";
        return replaced&&!name.EndsWith("_replaced",StringComparison.Ordinal)?name+"_replaced":name;
    }
    public static string Code { get; private set; }=LanguagePreference.Read();
    public static bool English=>Code.StartsWith("en",StringComparison.OrdinalIgnoreCase);
    public static event Action? Changed;
    public static void SetLanguage(string code,bool persist=true) {
        if(code is not ("en" or "zh-Hans"))return;
        Code=code;
        if(persist) {
            string file=LanguagePreference.FilePath;
            Directory.CreateDirectory(Path.GetDirectoryName(file)!);
            File.WriteAllText(file,code);
        }
        Changed?.Invoke();
    }
    private static readonly Dictionary<string,string> Values=Load();
    private static Dictionary<string,string> Load() {
        foreach(string root in new[]{AppContext.BaseDirectory,Environment.CurrentDirectory}) {
            string file=Path.Combine(root,"iidxviewer","locales","en.json");
            if(File.Exists(file))return JsonSerializer.Deserialize<Dictionary<string,string>>(File.ReadAllText(file))??new();
        }
        return new();
    }
    private sealed record Pattern(Regex Regex,string Value,string[] Slots);
    private static readonly List<Pattern> Patterns=Values.Where(p=>Regex.IsMatch(p.Key,@"\{\d+\}")).Select(p=>{
        var slots=Regex.Matches(p.Key,@"\{\d+\}").Select(m=>m.Value).ToArray();
        string regex="\\A"+Regex.Replace(Regex.Escape(p.Key),@"\\\{\d+}","(.*?)")+"\\z";
        return new Pattern(new Regex(regex,RegexOptions.Singleline|RegexOptions.CultureInvariant,TimeSpan.FromMilliseconds(50)),p.Value,slots);
    }).OrderByDescending(p=>p.Regex.ToString().Length).ToList();
    private static readonly Dictionary<string,string> Cache=new();
    private sealed record OriginalText(string Value);
    private static readonly ConditionalWeakTable<string,OriginalText> Originals=new();
    private static string Remember(string shown,string original) {
        if(!ReferenceEquals(shown,original))Originals.GetValue(shown,_=>new OriginalText(original));
        return shown;
    }
    public static string LabeledName(string name, string? label) =>
        !string.IsNullOrEmpty(label) && name.StartsWith(label,StringComparison.Ordinal)
            ? Tr(label) + name[label.Length..] : name;

    public static T Tr<T>(T value)=>value is string text ? (T)(object)Translate(text) : value;
    private static string Translate(string text) {
        if(!English||!text.Any(c=>c is >= '\u4e00' and <= '\u9fff'))return text;
        if(Values.TryGetValue(text,out string? direct))return Remember(direct,text);
        lock(Cache)if(Cache.TryGetValue(text,out string? cached))return Remember(cached,text);
        // Keep templates within a single diagnostic or layer row.
        string result=text.Contains('\n')
            ? string.Join("\n",text.ReplaceLineEndings("\n").Split('\n').Select(Translate))
            : TranslateLine(text);
        if(text.Length<=65536)lock(Cache){if(Cache.Count>=4096)Cache.Clear();Cache[text]=result;}
        return Remember(result,text);
    }
    private static string TranslateLine(string text) {
        int colon=text.IndexOf('：');
        string? prefix=null;
        if(colon>=0) {
            string key=text[..colon].Trim();
            if(Values.TryGetValue(key,out var label)) {
                prefix=new string(' ',text.TakeWhile(c=>c==' ').Count())+label+": ";
                if(key is "资源" or "动画" or "图像" or "标签" or "路径引用" or "动画名引用" or "同名引用（目录不符）" or "游戏 DLL")
                    return prefix+text[(colon+1)..];
            }
        }
        foreach(var pattern in Patterns) {
            var match=pattern.Regex.Match(text);if(!match.Success)continue;
            string result=pattern.Value;
            for(int i=0;i<pattern.Slots.Length;i++)result=result.Replace(pattern.Slots[i],Translate(match.Groups[i+1].Value),StringComparison.Ordinal);
            return result;
        }
        return prefix is null ? text : prefix+Translate(text[(colon+1)..]);
    }
    private sealed class State {
        public readonly Dictionary<string,(string Original,string Shown)> Strings=new();
        public bool Watched;
    }
    private static readonly ConditionalWeakTable<DependencyObject,State> States=new();
    private static string Display(DependencyObject item,string name,string text) {
        var state=States.GetOrCreateValue(item);
        string original=state.Strings.TryGetValue(name,out var old)&&old.Shown==text ? old.Original : Originals.TryGetValue(text,out var origin) ? origin.Value : text;
        string shown=Tr(original);state.Strings[name]=(original,shown);return shown;
    }
    public static void Apply(DependencyObject root) {
        if(root is FrameworkElement element) {
            string name=AutomationProperties.GetName(element);
            if(!string.IsNullOrEmpty(name))AutomationProperties.SetName(element,Display(root,"AutomationName",name));
            var state=States.GetOrCreateValue(root);
            if(!state.Watched){state.Watched=true;element.Loaded+=(_,_)=>Apply(element);}
        }
        if(root is TextBlock label&&label.Tag as string!="data")label.Text=Display(root,"Text",label.Text);
        if(root is TextBox input)input.PlaceholderText=Display(root,"PlaceholderText",input.PlaceholderText);
        if(root is ContentControl content&&content.Content is string text&&root is not ComboBoxItem)content.Content=Display(root,"Content",text);
        if(ToolTipService.GetToolTip(root) is string tip)ToolTipService.SetToolTip(root,Display(root,"Tooltip",tip));
        if(root is ComboBox choice&&choice.ItemTemplate is null&&(choice.ItemsSource is IEnumerable<string>||choice.Items.Cast<object>().Any(x=>x is string))) {
            choice.ItemTemplate=ChoiceTemplate();
        }
        if(root is ComboBox cb&&cb.Header is string ch)cb.Header=Display(root,"Header",ch);
        if(root is NumberBox nb&&nb.Header is string nh)nb.Header=Display(root,"Header",nh);
        if(root is TextBox tb&&tb.Header is string th)tb.Header=Display(root,"Header",th);
        if(root is Slider sl&&sl.Header is string sh)sl.Header=Display(root,"Header",sh);
        if(root is Expander ex&&ex.Header is string eh)ex.Header=Display(root,"Header",eh);
        if(root is TabViewItem tab&&tab.Header is string title)tab.Header=Display(root,"Header",title);
        if(root is SelectorBar tabs)foreach(var item in tabs.Items)item.Text=Display(item,"Text",item.Text);
        if(root is Button button&&button.Flyout is { } flyout)ApplyFlyout(flyout);
        if(root is DropDownButton drop&&drop.Flyout is { } menu)ApplyFlyout(menu);
        for(int i=0;i<VisualTreeHelper.GetChildrenCount(root);i++)Apply(VisualTreeHelper.GetChild(root,i));
    }
    public static DataTemplate ChoiceTemplate()=>(DataTemplate)XamlReader.Load("<DataTemplate xmlns='http://schemas.microsoft.com/winfx/2006/xaml/presentation'><TextBlock Text='{Binding Converter={StaticResource InterfaceText}}'/></DataTemplate>");
    private static void ApplyFlyout(FlyoutBase flyout) {
        var state=States.GetOrCreateValue(flyout);
        if(!state.Watched){state.Watched=true;flyout.Opened+=(_,_)=>ApplyFlyout(flyout);}
        if(flyout is Flyout panel&&panel.Content is { } content)Apply(content);
        if(flyout is MenuFlyout menu)foreach(var item in menu.Items) {
            if(item is MenuFlyoutItem action)action.Text=Display(action,"Text",action.Text);
            if(item is MenuFlyoutSubItem group) {
                group.Text=Display(group,"Text",group.Text);
                foreach(var child in group.Items)if(child is MenuFlyoutItem leaf)leaf.Text=Display(leaf,"Text",leaf.Text);
            }
        }
    }
    public static void RefreshChoices(DependencyObject root) {
        if(root is ComboBox choice&&(choice.ItemsSource is IEnumerable<string>||choice.Items.Cast<object>().Any(x=>x is string)))choice.ItemTemplate=ChoiceTemplate();
        for(int i=0;i<VisualTreeHelper.GetChildrenCount(root);i++)RefreshChoices(VisualTreeHelper.GetChild(root,i));
    }
}

public sealed class InterfaceText : DependencyObject, IValueConverter {
    public object Convert(object value,Type targetType,object parameter,string language)=>I18n.Tr(value);
    public object ConvertBack(object value,Type targetType,object parameter,string language)=>throw new NotSupportedException();
}
