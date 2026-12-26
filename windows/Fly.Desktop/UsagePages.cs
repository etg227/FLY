using Microsoft.UI.Xaml.Automation;
using Windows.ApplicationModel.DataTransfer;

namespace Fly.Desktop;

internal sealed partial class MainWindow
{
    Action? updateUsagePage, updateLogPage;

    void RefreshUsage()
    {
        if (!closed && screen == Screen.Usage) updateUsagePage?.Invoke();
    }

    void RefreshLog()
    {
        if (!closed && screen == Screen.Logs) updateLogPage?.Invoke();
    }

    Grid UsagePage()
    {
        var down = Label("", 23, Blue, true);
        var up = Label("", 23, Ink, true);
        var spotify = Note("");
        var live = Surface(Stack(10, Across(
            (-1, Stack(3, Label("↓  下载", 13, Muted), down)),
            (-1, Stack(3, Label("↑  上传", 13, Muted), up))), spotify), 20, 19);
        live.Background = Gradient(0xE0F1FF, 0xF1F9FF);

        var periods = new[] { Label("本次连接"), Label("今天"), Label("本月") };
        var proxied = periods.Select(_ => Label("", 15, Blue, true)).ToArray();
        var direct = periods.Select(_ => Label("", 15, Ink, true)).ToArray();
        static Grid Values(TextBlock title, TextBlock route, TextBlock local)
        {
            route.HorizontalAlignment = local.HorizontalAlignment = H.Right;
            return Across((86, title), (-1, route), (-1, local));
        }
        var table = Stack(15, Values(Label("用量", 15, Ink, true), Label("加速", 13, Blue), Label("直连", 13, Muted)));
        for (int i = 0; i < periods.Length; i++)
            table.Children.Add(Values(periods[i], proxied[i], direct[i]));
        table.Children.Add(Note("按连接采样，短连接可能漏计。实际用量以订阅服务商为准。"));

        var dates = new TextBlock[7];
        var values = new TextBlock[7];
        var bars = new Grid[7];
        var history = Stack(10, Across((-1, Label("最近 7 天", 16, Ink, true)), (0, Label("加速用量", 13, Blue))));
        for (int i = 0; i < bars.Length; i++)
        {
            dates[i] = Label("", 13, Muted);
            values[i] = Label("", 13, Ink, true);
            values[i].HorizontalAlignment = H.Right;
            bars[i] = Across((-1, new Border { Background = Paint(0x3986D7), CornerRadius = new(4) }), (-1, new Grid()));
            var track = new Border { Height = 8, Background = Paint(0xEAF1FA), CornerRadius = new(4), Child = bars[i] };
            history.Children.Add(Across((53, dates[i]), (-1, track), (91, values[i])));
        }

        var left = Stack(12, live, Surface(table), QuotaPanel());
        var right = Surface(history);
        right.VerticalAlignment = V.Top;
        var content = new Grid { Children = { left, right } };
        content.RowDefinitions.Add(new() { Height = GridLength.Auto });
        content.RowDefinitions.Add(new() { Height = GridLength.Auto });
        content.ColumnDefinitions.Add(new() { Width = new(1, GridUnitType.Star) });
        content.ColumnDefinitions.Add(new());
        void Arrange(bool sideBySide)
        {
            content.ColumnDefinitions[1].Width = sideBySide ? new(1, GridUnitType.Star) : new(0);
            Grid.SetColumn(right, sideBySide ? 1 : 0);
            Grid.SetRow(right, sideBySide ? 0 : 1);
            right.Margin = sideBySide ? new(12, 0, 0, 0) : new(0, 12, 0, 0);
        }
        Arrange(wide);
        content.SizeChanged += (_, e) =>
        {
            if ((e.NewSize.Width >= 710) != (Grid.GetColumn(right) == 1)) Arrange(e.NewSize.Width >= 710);
        };
        var result = Interior("流量统计", new ScrollViewer { Content = content, HorizontalContentAlignment = H.Stretch, HorizontalScrollMode = ScrollMode.Disabled });

        void Update()
        {
            var meter = model.Meter;
            down.Text = $"{Bytes(meter.DownloadSpeed)}/s";
            up.Text = $"{Bytes(meter.UploadSpeed)}/s";
            spotify.Visibility = Visible(meter.SpotifyReceived || (model.Active && model.Selected.Any(r => r.Id == "spotify")));
            spotify.Text = meter.SpotifyReceived ? "Spotify 客户端已通过日本节点收到数据" : "等待 Spotify 客户端回包";
            periods[0].Text = model.Active ? "本次连接" : "上次连接";
            void Fill(int row, (long Proxied, long Direct) counts)
            {
                proxied[row].Text = Bytes(counts.Proxied);
                direct[row].Text = Bytes(counts.Direct);
            }
            Fill(0, (meter.ProxiedBytes, meter.DirectBytes));
            Fill(1, model.History.Totals(false));
            Fill(2, model.History.Totals(true));
            var days = model.History.LastWeek();
            double peak = Math.Max(1, days.Max(d => d.Proxied));
            for (int i = 0; i < days.Length; i++)
            {
                dates[i].Text = i == 6 ? "今天" : days[i].Day.ToString("MM/dd");
                values[i].Text = Bytes(days[i].Proxied);
                double fraction = days[i].Proxied / peak;
                bars[i].ColumnDefinitions[0].Width = new(fraction, GridUnitType.Star);
                bars[i].ColumnDefinitions[1].Width = new(1 - fraction, GridUnitType.Star);
            }
        }
        updateUsagePage = Update;
        result.Unloaded += (_, _) => { if (updateUsagePage == Update) updateUsagePage = null; };
        Update();
        return result;
    }

    Border QuotaPanel()
    {
        var urls = model.Settings.SubscriptionUrls;
        bool enabled = model.Settings.SubscriptionMode && urls.Length > 0;
        var rows = Stack(10, Note(enabled ? "点击查询，向已配置的订阅服务商获取剩余流量。" : "添加订阅后可查询剩余流量。"));
        CancellationTokenSource? inFlight = null;
        Button fetch = null!;
        fetch = Command("查询", Fetch);
        fetch.Visibility = Visible(enabled);
        var card = Surface(Stack(8, Across((-1, Label("订阅额度", 16, Ink, true)), (0, fetch)), rows));
        card.Unloaded += (_, _) => inFlight?.Cancel();
        return card;

        async void Fetch()
        {
            if (inFlight != null || quitting || !enabled) return;
            using var request = CancellationTokenSource.CreateLinkedTokenSource(lifetime.Token);
            inFlight = request;
            fetch.IsEnabled = false;
            rows.Children.Clear();
            rows.Children.Add(Note("正在查询订阅额度…"));
            try
            {
                var quotas = await NodeSources.QuotasAsync(urls, request.Token);
                if (request.IsCancellationRequested || screen != Screen.Usage) return;
                rows.Children.Clear();
                foreach (var quota in quotas)
                {
                    long used = quota.Upload + quota.Download;
                    var remaining = quota.Total > 0 ? $"剩余 {Bytes(Math.Max(0, quota.Total - used))}" : $"已用 {Bytes(used)}";
                    var item = Stack(6, Across((-1, Label($"订阅 {quota.Source}")), (0, Label(remaining, 14, Blue, true))));
                    if (quota.Total > 0)
                    {
                        var bar = new ProgressBar { Value = Math.Min(100, used * 100d / quota.Total) };
                        AutomationProperties.SetName(bar, $"订阅 {quota.Source} 已用比例");
                        item.Children.Add(bar);
                    }
                    string details = quota.Total > 0 ? $"已用 {Bytes(used)} / {Bytes(quota.Total)}" : "未提供总额度";
                    if (quota.Expire is > 0 and <= 253402300799L)
                        details += $" · {DateTimeOffset.FromUnixTimeSeconds(quota.Expire).ToLocalTime():yyyy-MM-dd} 到期";
                    item.Children.Add(Note(details));
                    rows.Children.Add(item);
                }
                if (quotas.Length < urls.Length)
                    rows.Children.Add(Note($"有 {urls.Length - quotas.Length} 个订阅未返回额度，可能不支持查询或暂时无法连接。"));
            }
            catch (Exception)
            {
                if (!request.IsCancellationRequested && screen == Screen.Usage)
                {
                    rows.Children.Clear();
                    rows.Children.Add(Note("查询失败，请稍后重试。"));
                }
            }
            finally
            {
                inFlight = null;
                if (!request.IsCancellationRequested) fetch.IsEnabled = true;
            }
        }
    }

    Grid LogPage()
    {
        var lines = Note("");
        lines.IsTextSelectionEnabled = true;
        lines.FontFamily = new FontFamily("Consolas");
        lines.Foreground = Paint(Ink);
        lines.LineHeight = 23;
        var scroll = new ScrollViewer { Content = lines, HorizontalContentAlignment = H.Stretch, HorizontalScrollMode = ScrollMode.Disabled };
        var empty = Label("暂无运行日志", 15, Muted);
        empty.HorizontalAlignment = H.Center;
        var copy = Command("复制", () =>
        {
            try
            {
                var data = new DataPackage();
                data.SetText(model.LogText);
                bool ok = Clipboard.SetContentWithOptions(data,
                    new ClipboardContentOptions { IsAllowedInHistory = false, IsRoamable = false });
                Message(ok ? "已复制运行日志。" : "剪贴板暂时不可用。");
            }
            catch (Exception) { Message("剪贴板暂时不可用。"); }
        });
        var clear = Command("清空", model.ClearLog);
        var hint = Note("仅在内存中保留最近 200 条日志，退出后自动清除。");
        hint.Margin = new(3, 12, 0, 0);
        var result = Interior("运行日志", Surface(new Grid { Children = { scroll, empty } }), Row(8, copy, clear), hint);

        void Update()
        {
            bool follow = scroll.ScrollableHeight - scroll.VerticalOffset < 6;
            lines.Text = model.LogText;
            copy.IsEnabled = clear.IsEnabled = lines.Text.Length > 0;
            empty.Visibility = Visible(!copy.IsEnabled);
            if (follow) DispatcherQueue.TryEnqueue(() =>
            {
                if (!closed && result == page) scroll.ChangeView(null, scroll.ScrollableHeight, null, true);
            });
        }
        updateLogPage = Update;
        result.Unloaded += (_, _) => { if (updateLogPage == Update) updateLogPage = null; };
        Update();
        return result;
    }
}
