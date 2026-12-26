using Microsoft.UI.Windowing;
using Microsoft.UI.Xaml.Automation;
using Windows.Graphics;
using System.Numerics;
using System.Runtime.InteropServices;
using Windows.System;
using FlyWindow = Microsoft.UI.Xaml.Window;

namespace Fly.Desktop;

internal sealed partial class MainWindow : FlyWindow
{
    enum Screen { Home, Rules, Settings, Usage, Logs }
    readonly Grid root = new() { Background = Paint(0xF5F8FC) };
    readonly Grid deck = new();
    readonly Button back;
    readonly TextBox find = new()
    {
        PlaceholderText = "搜索应用或网站", CornerRadius = new(20), MaxLength = 80,
        Padding = new(35, 7, 8, 7), Background = Paint(0xFFFFFF, 218),
        BorderThickness = new(1), BorderBrush = Paint(Edge), Height = 38
    };
    readonly TextBlock noticeText = Note("");
    readonly Border notice = new() { Visibility = Visibility.Collapsed, Margin = new(18, 4, 18, 0),
        Padding = new(14, 10, 14, 10), CornerRadius = new(14) };
    readonly string dataRoot;
    readonly Dashboard model;
    readonly DesktopTray? tray;
    readonly CancellationTokenSource lifetime = new();
    readonly nint handle;
    readonly FrameworkElement home;
    readonly Button layout;
    FrameworkElement? page;
    Screen screen;
    int messageId;
    readonly Dictionary<FrameworkElement, int> transitions = new();
    int revision;
    bool wide, quitting, closed;
    bool skipFind;
    [DllImport("user32.dll")] static extern uint GetDpiForWindow(nint window);

    internal MainWindow(string path)
    {
        dataRoot = path;
        Program.Report("HWND");
        handle = WinRT.Interop.WindowNative.GetWindowHandle(this);
        Title = "FLY · WinUI 3";
        AppWindow.SetIcon(Path.Combine(AppContext.BaseDirectory, "Assets", "FLY.ico"));
        var queue = DispatcherQueue;
        Program.Report("Profile");
        model = new Dashboard(path, Path.Combine(AppContext.BaseDirectory, "rules"),
            action => queue.TryEnqueue(() => { if (!closed) action(); }));
        Program.Report("Chrome");
        if (Program.Smoke)
        {
            root.Loaded += (_, _) => Program.Report("Root loaded");
            root.SizeChanged += (_, e) => Program.Report("Root size " + e.NewSize);
        }
        Content = root;
        bool chrome = Program.Variant is not ("plain" or "body");
        if (chrome)
        {
        ExtendsContentIntoTitleBar = true;
        var bar = AppWindow.TitleBar;
        bar.ButtonBackgroundColor = bar.ButtonInactiveBackgroundColor = ColorOf(0, 0);
        bar.ButtonForegroundColor = ColorOf(Ink);
        bar.PreferredHeightOption = TitleBarHeightOption.Tall;
        }
        Program.Report("Search");
        var drag = new Grid { Background = Paint(0, 0), MinWidth = 16, Height = 52 };
        var box = new Grid { MaxWidth = 330, VerticalAlignment = V.Center };
        AutomationProperties.SetName(find, "搜索应用或网站");
        var searchIcon = Glyph("\uE721", 16, Muted);
        searchIcon.HorizontalAlignment = H.Left;
        searchIcon.Margin = new(12, 0, 0, 0);
        searchIcon.IsHitTestVisible = false;
        box.Children.Add(find);
        box.Children.Add(searchIcon);
        find.TextChanged += (_, _) =>
        {
            if (skipFind) return;
            if (screen != Screen.Rules && find.Text.Length > 0) Go(Screen.Rules);
            else if (screen == Screen.Rules) Filter();
        };
        find.KeyDown += (_, e) =>
        {
            if (e.Key == VirtualKey.Enter) { Go(Screen.Rules); e.Handled = true; }
        };
        back = Tap(Picture("mark", 32), "FLY · 主页", () => Go(Screen.Home));
        back.Padding = new(4);
        layout = Icon("\uE8A7", "切换宽屏和紧凑布局", () => Resize(!wide));
        var buttons = Row(1, Icon("\uE72C", "检查更新", CheckRelease), layout);
        var top = Across((50, back), (0, box), (-1, drag), (0, buttons), (142, new Grid()));
        top.Margin = new(6, 0, 0, 0);
        // Only empty chrome is draggable. Controls stay interactive at all DPI scales.
        top.ColumnDefinitions[1].MaxWidth = 285;
        top.ColumnDefinitions[2].MinWidth = 18;
        box.Width = 192;
        root.SizeChanged += (_, e) =>
        {
            box.Width = Math.Clamp(e.NewSize.Width - 298, 124, 285);
            if (wide == (e.NewSize.Width >= 760)) return;
            wide = e.NewSize.Width >= 760;
            UpdateHomeLayout();
            if (screen == Screen.Rules) Columns();
        };
        Program.Report("Home controls");
        home = HomePage();
        Program.Report("Attach root");
        notice.Child = noticeText;
        root.Children.Add(Down((54, top), (0, notice), (-1, deck)));
        if (chrome) SetTitleBar(drag);

        root.KeyDown += (_, e) =>
        {
            if (e.Key == VirtualKey.Escape && screen != Screen.Home) { Go(Screen.Home); e.Handled = true; }
            if (e.Key == VirtualKey.GoBack) { Go(Screen.Home); e.Handled = true; }
        };
        model.Changed += Render;
        model.Sampled += Rates;
        model.Logged += RefreshLog;
        Program.Report("First render");
        Go(Screen.Home);
        Render();
        if (Program.Variant != "")
        {
            var inner = (Grid)root.Children[0];
            inner.Children.Clear();
            Content = Program.Variant switch {
                "plain" => new Grid { Children = { Label("FLY") } },
                "body" => deck, "header" => top, "input" => new TextBox { PlaceholderText = "搜索" },
                "tap" => Tap(Label("FLY"), "Open", () => { }),
                "text" => Label("下午好，欢迎回来", 26, Ink, true),
                "image" => Picture("flight-378", 300),
                "symbol" => Glyph("\uE72C"), "progress" => new ProgressRing(),
                "raw" => new Button {Content="FLY"},
                "toggle" => new ToggleSwitch(),
                "pane" => Surface(Tap(Picture("mark",32), "打开", () => {})),
                _ => root
            };
        }
        Program.Report("Window size");
        Resize(false);
        Program.Report("Ready for activation");
        if (!Program.Smoke) tray = new DesktopTray(handle, Show, Quit);
        AppWindow.Closing += (_, e) =>
        {
            if (closed) return;
            e.Cancel = true;
            if (model.Settings.CloseToTray && tray?.Available == true && !quitting) AppWindow.Hide();
            else Quit();
        };
    }

    void Resize(bool landscape)
    {
        var area = DisplayArea.GetFromWindowId(AppWindow.Id, DisplayAreaFallback.Primary).WorkArea;
        var scale = GetDpiForWindow(handle) / 96d;
        int w = Math.Min(area.Width, (int)((landscape ? 1000 : 522) * scale));
        int h = Math.Min(area.Height, (int)((landscape ? 704 : 864) * scale));
        if (AppWindow.Presenter is OverlappedPresenter p)
        {
            if (p.State == OverlappedPresenterState.Maximized) p.Restore();
            p.PreferredMinimumWidth = Math.Min(area.Width, (int)(448 * scale));
            p.PreferredMinimumHeight = Math.Min(area.Height, (int)(546 * scale));
        }
        AppWindow.MoveAndResize(new RectInt32(area.X + (area.Width - w) / 2, area.Y + (area.Height - h) / 2, w, h));
    }

    void Show()
    {
        if (quitting) return;
        AppWindow.Show();
        if (AppWindow.Presenter is OverlappedPresenter { State: OverlappedPresenterState.Minimized } p) p.Restore();
        Activate();
    }

    async void Quit()
    {
        if (quitting) return;
        quitting = true;
        lifetime.Cancel();
        await model.StopAsync();
        closed = true;
        tray?.Dispose();
        Close();
    }

    void Go(Screen next)
    {
        if (next == screen && page != null) return;
        if (next != Screen.Rules)
        {
            skipFind = true;
            find.Text = "";
            skipFind = false;
        }
        screen = next;
        back.Content = next == Screen.Home ? Picture("mark", 32) : Glyph("\uE72B", 20);
        var old = page;
        page = next switch {
            Screen.Rules => RulesPage(),
            Screen.Settings => SettingsPage(),
            Screen.Usage => UsagePage(),
            Screen.Logs => LogPage(),
            _ => home
        };
        transitions.Remove(page);
        bool alreadyVisible = deck.Children.Contains(page);
        if (alreadyVisible) Canvas.SetZIndex(page, ++revision);
        else if (old != null)
        {
            page.Opacity = 0;
            page.Translation = new Vector3(next == Screen.Home ? -18 : 26, 6, 0);
        }
        if (!alreadyVisible)
        {
            Canvas.SetZIndex(page, ++revision);
            deck.Children.Add(page);
        }
        page.IsHitTestVisible = true;
        if (old != null)
        {
            old.IsHitTestVisible = false;
            Motion.Fade(old, 0, 118);
            Motion.Spring(old, "Translation", new(next == Screen.Home ? 25 : -15, 0, 0));
            RemoveAfterFade(old);
            Motion.Spring(page, "Translation", Vector3.Zero, 330);
            Motion.Fade(page, 1, 184);
        }
        if (screen == Screen.Rules) Filter();
        Render();
    }

    async void RemoveAfterFade(FrameworkElement item)
    {
        int token = ++revision;
        transitions[item] = token;
        if (Motion.Enabled) await Task.Delay(155);
        if (closed || item == page || transitions.GetValueOrDefault(item) != token) return;
        transitions.Remove(item);
        deck.Children.Remove(item);
    }

    async void Message(string text, bool error = false)
    {
        int id = ++messageId;
        noticeText.Text = text;
        noticeText.Foreground = Paint(error ? 0x943D33u : Blue);
        notice.Background = Paint(error ? 0xFCEAE6u : 0xE0F0FFu);
        notice.Visibility = Visibility.Visible;
        if (error) model.Log(text);
        await Task.Delay(error ? 7800 : 3600);
        if (!closed && id == messageId) notice.Visibility = Visibility.Collapsed;
    }

    void ReportError(Exception error) => Message(error switch {
        ArgumentException or InvalidOperationException or InvalidDataException => error.Message,
        UnauthorizedAccessException => "没有文件写入权限，请将 FLY 解压到可写目录。",
        IOException => "文件读写失败，请检查目录和文件占用。",
        _ => "操作未完成，请检查设置后重试。"
    }, true);

    async void CheckRelease()
    {
        try
        {
            Message("正在检查正式版本…");
            string? tag = await Releases.NewerAsync(lifetime.Token);
            if (closed) return;
            if (tag == null) { Message("目前没有比此预览版更新的正式版本。"); return; }
            if (await Confirm("发现新版 " + tag, "前往 GitHub 查看更新说明和下载文件？", "查看发布页"))
                await Launcher.LaunchUriAsync(new Uri("https://github.com/etg227/FLY/releases/latest"));
        }
        catch (Exception e) { if (!quitting) ReportError(e); }
    }

    async Task<bool> Confirm(string title, string description, string primary)
    {
        var dialog = new ContentDialog { XamlRoot = root.XamlRoot, Title = title,
            Content = Note(description), PrimaryButtonText = primary, CloseButtonText = "取消" };
        return await dialog.ShowAsync() == ContentDialogResult.Primary;
    }

    static Grid Interior(string title, FrameworkElement body, FrameworkElement? tools = null, FrameworkElement? bottom = null)
    {
        var head = Across((-1, Label(title, 25, Ink, true)), (0, tools ?? new Grid()));
        head.Margin = new(2, 4, 0, 16);
        var result = Down((0, head), (-1, body), (0, bottom ?? new Grid()));
        result.Margin = new(21, 8, 21, 18);
        result.MaxWidth = 930;
        return result;
    }
}
