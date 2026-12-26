using Microsoft.UI.Xaml.Automation;
using System.Numerics;

namespace Fly.Desktop;

internal sealed partial class MainWindow
{
    readonly TextBlock greeting = Label("", 26, Ink, true), scope = Label("", 14, Muted);
    readonly TextBlock status = Label("", 19, Ink, true), detail = Label("", 14, Blue);
    readonly TextBlock primary = Label("", 22, 0x103F6A, true), secondary = Label("", 14, 0x2B567F);
    readonly Image plane = Picture("flight-378", 368);
    readonly Image boost = Picture("boost", 64);
    readonly TextBlock speed = Label("", 13, Muted);
    readonly ProgressRing spinner = new() { Width = 17, Height = 17 };
    readonly Border dot = new() { CornerRadius = new(5), Height = 9, Width = 9 };
    readonly Button apply = new() { Content = "重新应用", CornerRadius = new(16) };
    readonly Grid hero = new();
    Button action = null!, link = null!;
    Grid landing = null!;
    FrameworkElement controls = null!, intro = null!, connection = null!;
    SessionState? previous;
    string? reported;
    bool applying;

    Grid HomePage()
    {
        greeting.Text = (DateTime.Now.Hour switch { < 6 => "夜深了", < 12 => "早上好", < 18 => "下午好", _ => "晚上好" }) + "，欢迎回来";
        var rules = Tap(scope, "管理分流规则", () => Go(Screen.Rules));
        rules.Padding = new(0, 3, 0, 3);
        rules.MinHeight = 28;
        rules.HorizontalAlignment = H.Left;
        var japan = Tap(Picture("japan", 54), "日本 · 节点与订阅", () => Go(Screen.Settings));
        japan.Padding = new(2);
        intro = Across((-1, Stack(3, greeting, rules)), (0, japan));
        intro.Margin = new(12, 10, 10, 0);
        plane.MaxHeight = plane.MaxWidth = 380;
        plane.Height = plane.Width = double.NaN;
        plane.Margin = new(12, 4, 12, 0);
        plane.HorizontalAlignment = H.Stretch;
        plane.VerticalAlignment = V.Stretch;
        plane.IsHitTestVisible = false;
        var title = Across((26, new Grid { Children = { dot, spinner } }), (-1, status));
        title.HorizontalAlignment = H.Center;
        link = Tap(detail, "节点与订阅", () =>
        {
            if (model.State == SessionState.Running) ChangeNode();
            else if (!model.Active) Go(Screen.Settings);
        });
        link.HorizontalAlignment = H.Center;
        link.MinHeight = 30;
        link.MaxWidth = 405;
        link.Padding = new(6, 3, 6, 3);
        speed.HorizontalAlignment = H.Center;
        apply.Click += (_, _) => Reapply();
        apply.HorizontalAlignment = H.Center;
        connection = Stack(3, title, link, speed, apply);
        connection.Margin = new(6, 4, 6, 16);
        var navigation = Across(
            (47, Icon("\uE713", "设置", () => Go(Screen.Settings))),
            (-1, Nav("\uE8AB", "分流规则", Screen.Rules)),
            (-1, Nav("\uE9D2", "流量统计", Screen.Usage)),
            (47, Icon("\uE8A5", "运行日志", () => Go(Screen.Logs))));
        var dock = Surface(navigation, 30, 6);
        var arrow = Glyph("\uE76C", 17, 0x285784);
        var caption = Stack(3, primary, secondary);
        caption.VerticalAlignment = V.Center;
        var content = Across((78, boost), (-1, caption), (34, arrow));
        action = Tap(content, "一键加速", Toggle);
        action.HorizontalAlignment = H.Stretch;
        action.HorizontalContentAlignment = H.Stretch;
        action.Height = 86;
        action.Padding = new(6, 5, 6, 5);
        action.BorderBrush = Paint(0xBCD6F2);
        var launch = Surface(action, 25, 7);
        controls = Stack(10, dock, launch);
        controls.Margin = new(0, 0, 0, 4);
        landing = Down((0, intro), (-1, plane), (0, connection), (0, controls));
        landing.Margin = new(16, 7, 16, 14);
        landing.MaxWidth = 1100;
        foreach (var panel in new[] { dock, launch })
        {
            var shadow = new ThemeShadow();
            panel.Shadow = shadow;
            panel.Translation = new(0, 0, 22);
            shadow.Receivers.Add(hero);
        }
        hero.Margin = new(0);
        return new Grid { Children = { hero, landing } };
    }

    Button Nav(string code, string title, Screen target)
    {
        var item = Tap(Row(9, Glyph(code, 16), Label(title, 14, Ink, true)), title, () => Go(target));
        item.HorizontalAlignment = H.Stretch;
        item.CornerRadius = new(22);
        item.Margin = new(3, 0, 3, 0);
        item.Background = Paint(0xF7FAFE);
        item.BorderBrush = Paint(Edge);
        item.Height = 42;
        return item;
    }

    void UpdateHomeLayout()
    {
        if (landing == null) return;
        landing.ColumnDefinitions.Clear();
        if (wide)
        {
            landing.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
            landing.ColumnDefinitions.Add(new() { Width = new(412) });
        }
        Grid.SetColumn(plane, 0);
        Grid.SetRow(plane, wide ? 0 : 1);
        Grid.SetRowSpan(plane, wide ? 4 : 1);
        foreach (var item in new[] { intro, connection, controls }) Grid.SetColumn(item, wide ? 1 : 0);
        intro.Margin = wide ? new(4, 38, 8, 0) : new(12, 10, 10, 0);
        landing.Margin = wide ? new(18, 10, 25, 30) : new(16, 4, 16, 14);
    }

    void Render()
    {
        if (closed) return;
        var chosen = model.Selected;
        int apps = chosen.Count(r => r.IsApp);
        scope.Text = $"已选 {apps} 个应用和 {chosen.Length - apps} 组网站";
        var state = model.State;
        var running = state == SessionState.Running;
        var waiting = state is SessionState.Starting or SessionState.Stopping or SessionState.Recovering;
        status.Text = state switch
        {
            SessionState.Starting => "正在连接日本节点",
            SessionState.Recovering => "节点不可用 · 等待恢复",
            SessionState.Stopping => "正在停止",
            SessionState.Running => "已连接",
            _ => "未连接"
        };
        spinner.IsActive = waiting;
        spinner.Visibility = Visible(waiting);
        dot.Visibility = Visible(!waiting);
        dot.Background = Paint(running ? 0x19AA78u : 0x95A6BCu);
        detail.Text = running && model.Node != null
            ? model.Switching ? "正在切换…" : $"{model.Node.Name}  ·  {model.Node.DelayMs} ms   换节点 ›"
            : model.Active ? "仅加速已选规则" : model.Settings.SubscriptionMode
                ? $"管理订阅 · {model.Settings.SubscriptionUrls.Length} 个来源  ›" : "添加订阅或本地节点  ›";
        link.IsEnabled = !waiting && !model.Switching;
        AutomationProperties.SetName(link, detail.Text);
        apply.Visibility = Visible(model.Pending && running);
        apply.IsEnabled = !applying;
        primary.Text = state switch { SessionState.Starting => "取消连接", SessionState.Stopping => "正在停止",
            SessionState.Idle => "一键加速", _ => "停止加速" };
        secondary.Text = model.Pending ? "设置已更改 · 等待重新应用" :
            model.Active ? "已选规则 · 其他流量直连" : "日本 · 自动选线";
        action.IsEnabled = !applying && state != SessionState.Stopping;
        AutomationProperties.SetName(action, primary.Text);
        ToolTipService.SetToolTip(action, primary.Text);
        if (state != previous)
        {
            action.Background = model.Active ? Gradient(0xC7F5EB, 0xF4FAFF) : Gradient(0xC9E6FF, 0xF3F9FF);
            Motion.Spring(plane, "Translation", running ? new(8, -12, 0) : waiting ? new(-5, 6, 0) : Vector3.Zero, 480);
            previous = state;
        }
        if (model.Error != null && reported != model.Error) Message(model.Error, true);
        reported = model.Error;
        Rates();
    }

    void Rates()
    {
        var m = model.Meter;
        speed.Visibility = Visible(model.State == SessionState.Running);
        speed.Text = $"{model.Elapsed:hh\\:mm\\:ss}    ↓ {Bytes(m.DownloadSpeed)}/s    ↑ {Bytes(m.UploadSpeed)}/s";
        if (screen == Screen.Usage) RefreshUsage();
    }

    async void Toggle()
    {
        try
        {
            if (model.Active) { await model.StopAsync(); return; }
            if (model.Selected.Length == 0) { Go(Screen.Rules); Message("请先选择要加速的应用或网站。"); return; }
            if (model.Settings.SubscriptionMode ? model.Settings.SubscriptionUrls.Length == 0 :
                !File.ReadLines(Path.Combine(dataRoot, "private", "nodes.yaml")).Any(s => s.Contains("name", StringComparison.OrdinalIgnoreCase)))
            {
                Go(Screen.Settings);
                Message("先粘贴一条订阅链接，或导入本地 YAML 节点文件。");
                return;
            }
            model.Start();
        }
        catch (Exception error) { ReportError(error); }
    }

    async void Reapply()
    {
        if (applying) return;
        applying = true;
        try
        {
            await model.StopAsync();
            if (!quitting && model.Error == null && model.Selected.Length != 0) model.Start();
        }
        catch (Exception e) { ReportError(e); }
        finally { applying = false; Render(); }
    }

    async void ChangeNode()
    {
        try { await model.SwitchAsync(); }
        catch (Exception e) { if (model.Active) ReportError(e); }
    }
}
