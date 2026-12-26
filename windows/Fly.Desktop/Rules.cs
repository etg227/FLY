using Microsoft.UI.Xaml.Automation;
using Windows.Storage.Pickers;

namespace Fly.Desktop;

internal sealed partial class MainWindow
{
    Grid list = null!;
    ComboBox category = null!;
    TextBlock ruleCount = null!;
    Button all = null!, off = null!;
    Rule[] matches = [];
    bool twoColumns;
    Grid? rulesView;
    Options? cardOptions;
    readonly Dictionary<Rule, Border> cards = new();

    Grid OpenRules()
    {
        rulesView ??= RulesPage();
        if (category.SelectedIndex != 0) category.SelectedIndex = 0;
        Filter();
        return rulesView;
    }

    Grid RulesPage()
    {
        ruleCount = Label("", 13, Muted);
        category = new ComboBox { Items = { "全部", "应用", "网站", "已选" }, SelectedIndex = 0, Width = 98,
            CornerRadius = new(14) };
        category.SelectionChanged += (_, _) => Filter();
        all = Command("全选", () => SelectVisible(true));
        off = Command("清空", () => SelectVisible(false));
        var filter = Across((0, category), (-1, new Grid()), (0, Row(7, all, off)));
        filter.Margin = new(0, 0, 0, 12);
        list = new Grid { ColumnSpacing = 10, RowSpacing = 9, VerticalAlignment = V.Top };
        var scroll = new ScrollViewer { Content = list, HorizontalScrollMode = ScrollMode.Disabled,
            HorizontalScrollBarVisibility = ScrollBarVisibility.Disabled };
        var bar = Across((-1, ruleCount), (0, Command("完成", () => Go(Screen.Home))));
        bar.Margin = new(1, 12, 0, 0);
        return Interior("分流规则", Down((0, filter), (-1, scroll)), Command("＋ 添加网站", AddSite), bar);
    }

    void Filter()
    {
        var query = find.Text.Trim();
        bool Includes(string value) => value.Contains(query, StringComparison.OrdinalIgnoreCase);
        var filtered = model.Rules.Where(r => (category.SelectedIndex switch
        {
            1 => r.IsApp, 2 => !r.IsApp, 3 => model.Settings.SelectedIds.Contains(r.Id), _ => true
        }) && (Includes(r.Name) || Includes(r.Id) || r.Domains.Any(Includes) || r.Processes.Any(Includes)))
        .ToArray();
        // Reuse the cards on return and during searches, but never show an
        // old toggle state, custom domain or EXE name after a settings change.
        if (!ReferenceEquals(cardOptions, model.Settings))
        {
            cards.Clear();
            cardOptions = model.Settings;
        }
        else if (matches.SequenceEqual(filtered) && list.Children.Count > 0)
        {
            Columns();
            CountRules();
            return;
        }
        matches = filtered;
        all.IsEnabled = off.IsEnabled = matches.Length != 0;
        list.Children.Clear();
        foreach (var item in matches)
        {
            if (!cards.TryGetValue(item, out var card)) cards[item] = card = RuleCard(item);
            list.Children.Add(card);
        }
        if (matches.Length == 0)
            list.Children.Add(Surface(Note("没有符合条件的规则。试试搜索域名或切换分类。")));
        Columns(true);
        CountRules();
    }

    void CountRules()
    {
        var count = model.Selected.Length;
        ruleCount.Text = model.Active && model.Pending ? $"已选 {count} 条 · 回主页重新应用" :
            $"已选 {count} / {model.Rules.Length} 条 · 自动保存";
    }

    void Columns(bool force = false)
    {
        if (list == null) return;
        bool split = wide && matches.Length > 1;
        if (!force && split == twoColumns) return;
        twoColumns = split;
        int count = twoColumns ? 2 : 1;
        list.ColumnDefinitions.Clear();
        list.RowDefinitions.Clear();
        for (int i = 0; i < count; i++) list.ColumnDefinitions.Add(new());
        for (int i = 0; i < list.Children.Count; i++)
        {
            if (i % count == 0) list.RowDefinitions.Add(new RowDefinition { Height = GridLength.Auto });
            var card = (FrameworkElement)list.Children[i];
            Grid.SetColumn(card, i % count);
            Grid.SetRow(card, i / count);
        }
    }

    Border RuleCard(Rule rule)
    {
        var selected = model.Settings.SelectedIds.Contains(rule.Id);
        var toggle = new ToggleSwitch { IsOn = selected, MinWidth = 52, Width = 52,
            OnContent = "", OffContent = "", VerticalAlignment = V.Center };
        AutomationProperties.SetName(toggle, "加速 " + rule.Name);
        string[] values = rule.IsApp ? rule.Processes : rule.Domains;
        string? extra = model.Settings.GameExes.GetValueOrDefault(rule.Id);
        var sub = Label(rule.IsApp
            ? string.Join(" · ", values) + (extra != null && rule.Id != "spotify" ? " + " + Path.GetFileName(extra) : "")
            : values.Length > 1 ? $"{values[0]} 等 {values.Length} 个域名" : values[0], 12, Muted);
        var words = Stack(3, Label(rule.Name, 15, Ink, true), sub);
        words.VerticalAlignment = V.Center;
        words.Margin = new(11, 0, 4, 0);
        ToolTipService.SetToolTip(words, string.Join(Environment.NewLine, values.Take(20)));
        var tools = Row(1);
        if (rule.Custom) tools.Children.Add(Icon("\uE74D", "移除网站", () => RemoveSite(rule)));
        else if (rule.IsApp && rule.Id != "spotify")
            tools.Children.Add(Icon("\uE8B7", "追加或重置 EXE 文件名", () => PickExe(rule)));
        tools.Children.Add(toggle);
        var mark = Badge(rule);
        var card = Surface(Across((38, mark), (-1, words), (0, tools)), 17, 12);
        void Tint() => card.BorderBrush = Paint(toggle.IsOn ? 0xBCD9F7u : Edge);
        Tint();
        toggle.Toggled += (_, _) =>
        {
            if (toggle.IsOn == model.Settings.SelectedIds.Contains(rule.Id)) return;
            try
            {
                var ids = model.Settings.SelectedIds.ToHashSet();
                if (toggle.IsOn) ids.Add(rule.Id); else ids.Remove(rule.Id);
                model.Select(ids);
                Tint();
                CountRules();
                if (category.SelectedIndex == 3) Filter();
            }
            catch (Exception e)
            {
                toggle.IsOn = model.Settings.SelectedIds.Contains(rule.Id);
                ReportError(e);
            }
        };
        return card;
    }

    static Border Badge(Rule rule)
    {
        var (color, letters) = rule.Id switch {
            "spotify" => (0x087745u, "S"), "discord" => (0x5262CEu, "D"),
            "twitter" => (0x172230u, "X"), "youtube" => (0xC43946u, "▶"),
            "google" => (0x256ACAu, "G"), "dmm" => (0x273652u, "D"),
            "nikke" => (0x596789u, "N"), "telegram" => (0x1684C2u, "T"),
            _ => (0x246AB4u, "")
        };
        FrameworkElement glyph = letters.Length > 0 ? Label(letters, 17, 0xFFFFFF, true) :
            Glyph(rule.IsApp ? "\uE7FC" : "\uE774", 17, 0xFFFFFF);
        glyph.HorizontalAlignment = H.Center;
        return new Border { Width = 38, Height = 38, CornerRadius = new(14), Child = glyph, Background = Paint(color) };
    }

    void SelectVisible(bool value)
    {
        try
        {
            var ids = model.Settings.SelectedIds.ToHashSet();
            foreach (var rule in matches) { if (value) ids.Add(rule.Id); else ids.Remove(rule.Id); }
            model.Select(ids);
            Filter();
        }
        catch (Exception e) { ReportError(e); }
    }

    async void AddSite()
    {
        var site = new TextBox { Header = "网址或域名", PlaceholderText = "example.com", MaxLength = 2048 };
        var name = new TextBox { Header = "显示名称（选填）", MaxLength = 120 };
        var error = Note("");
        error.Foreground = Paint(0xAE3036);
        var dialog = new ContentDialog { Title = "添加网站", XamlRoot = root.XamlRoot,
            Content = Stack(12, site, name, Note("仅匹配浏览器访问的这个域名及其子域名。"), error),
            PrimaryButtonText = "添加并启用", CloseButtonText = "取消", DefaultButton = ContentDialogButton.Primary };
        dialog.PrimaryButtonClick += (_, args) =>
        {
            try { model.Add(site.Text, name.Text); }
            catch (ArgumentException e) { args.Cancel = true; error.Text = e.Message; }
            catch (Exception) { args.Cancel = true; error.Text = "无法写入自定义规则。"; }
        };
        if (await dialog.ShowAsync() == ContentDialogResult.Primary)
        {
            category.SelectedIndex = 2;
            find.Text = "";
            Filter();
        }
    }

    async void RemoveSite(Rule rule)
    {
        try
        {
            if (!await Confirm("移除网站", "将从分流规则中删除“" + rule.Name + "”。", "移除")) return;
            model.Remove(rule.Id);
            Filter();
        }
        catch (Exception e) { ReportError(e); }
    }

    async void PickExe(Rule rule)
    {
        try
        {
            var files = new Dictionary<string, string>(model.Settings.GameExes);
            if (files.ContainsKey(rule.Id) && await Confirm("重置追加的 EXE", "恢复默认进程？取消后可重新选择文件。", "恢复默认"))
                files.Remove(rule.Id);
            else
            {
                var picker = new FileOpenPicker { FileTypeFilter = { ".exe" } };
                WinRT.Interop.InitializeWithWindow.Initialize(picker, handle);
                var file = await picker.PickSingleFileAsync();
                if (file == null) return;
                files[rule.Id] = RuleCompiler.ProcessName(file.Name);
            }
            model.Save(model.Settings with { GameExes = files });
            Filter();
        }
        catch (Exception e) { ReportError(e); }
    }
}
