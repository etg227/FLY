using Microsoft.UI.Xaml.Automation;
using System.Reflection;
using System.Text;
using System.Text.RegularExpressions;
using Windows.Storage.Pickers;
using WinRT.Interop;

namespace Fly.Desktop;

internal sealed partial class MainWindow
{
    Grid SettingsPage()
    {
        var options = model.Settings;
        var modes = new ComboBox { Items = { "订阅链接", "本地 YAML" }, SelectedIndex = options.SubscriptionMode ? 0 : 1,
            HorizontalAlignment = H.Stretch, CornerRadius = new(12) };
        AutomationProperties.SetName(modes, "节点来源");
        var nodes = Path.Combine(dataRoot, "private", "nodes.yaml");
        var status = Label("本地副本 · nodes.yaml", 14, Ink, true);
        string? candidate = null;

        static TextBox Input(string header, string text) => new()
        {
            Header = header, Text = text, CornerRadius = new(9),
            IsSpellCheckEnabled = false, IsTextPredictionEnabled = false
        };

        var urls = Input("每行一条 HTTP 或 HTTPS 链接", string.Join(Environment.NewLine, options.SubscriptionUrls));
        urls.AcceptsReturn = true;
        urls.TextWrapping = TextWrapping.Wrap;
        urls.Height = 146;
        urls.PlaceholderText = "粘贴订阅链接";
        urls.Visibility = Visibility.Collapsed;
        string[] ReadUrls() => urls.Text.Split(['\r', '\n'], StringSplitOptions.TrimEntries |
            StringSplitOptions.RemoveEmptyEntries).Distinct(StringComparer.Ordinal).ToArray();
        var summary = Label("", 14, Ink, true);
        var showCaption = Label("", 14, Blue, true);
        void UpdatePrivacy(bool editing)
        {
            var count = ReadUrls().Length;
            summary.Text = count == 0 ? "尚未添加订阅" : editing ? "正在编辑订阅" : $"已隐藏 {count} 条链接";
            showCaption.Text = editing ? "隐藏链接" : count == 0 ? "添加订阅" : "显示并编辑";
            urls.Visibility = Visible(editing);
            if (editing) urls.Focus(FocusState.Programmatic);
        }
        var show = Tap(showCaption, "显示或隐藏订阅链接", () => UpdatePrivacy(urls.Visibility != Visibility.Visible), true);
        UpdatePrivacy(false);
        var online = Stack(10, Across((-1, summary), (0, show)), urls,
            Note("链接保存在本机。请勿将订阅链接或配置文件分享给他人。"));
        Button choose = null!, save = null!;
        Grid view = null!;
        choose = Command("选择文件", PickNodes);
        var offline = Stack(10, Across((-1, status), (0, choose)),
            Note("支持含 proxies 列表的 .yaml 或 .yml 文件，最大 16 MB。保存时才会替换本地副本。"));
        void UpdateSource(bool useLinks)
        {
            online.Visibility = Visible(useLinks);
            offline.Visibility = Visible(!useLinks);
            if (!useLinks) UpdatePrivacy(false);
        }
        modes.SelectionChanged += (_, _) => UpdateSource(modes.SelectedIndex == 0);
        UpdateSource(options.SubscriptionMode);
        var provider = Surface(Stack(10, Label("节点来源", 16, Ink, true), modes, online, offline));

        var close = new ToggleSwitch { IsOn = options.CloseToTray, OnContent = "", OffContent = "", MinWidth = 0 };
        AutomationProperties.SetName(close, "关闭窗口时最小化到托盘");
        var general = Surface(Across((-1, Stack(4, Label("关闭到托盘", 15, Ink, true),
            Note("关闭窗口后继续在后台运行。"))), (0, close)));
        var port = Input("控制端口", options.Port.ToString());
        var timeout = Input("超时（毫秒）", options.TimeoutMs.ToString());
        var probe = Input("测速网址", options.ProbeUrl);
        var keywords = Input("日本节点关键词", string.Join(", ", options.Keywords));
        keywords.TextWrapping = TextWrapping.Wrap;
        var fields = Stack(12, Across((-1, port), (12, new Grid()), (-1, timeout)),
            probe, keywords, Note("关键词用逗号分隔。控制端口仅在本机监听。"));
        fields.Visibility = Visibility.Collapsed;
        var expand = Label("展开", 14, Blue, true);
        var edit = Tap(expand, "展开或收起高级设置", () =>
        {
            bool show = fields.Visibility != Visibility.Visible;
            fields.Visibility = Visible(show);
            expand.Text = show ? "收起" : "展开";
            if (show)
            {
                fields.Translation = new(0, -9, 0);
                Motion.Spring(fields, "Translation", System.Numerics.Vector3.Zero);
            }
        }, true);
        var advanced = Surface(Stack(12, Across((-1, Label("高级设置", 15, Ink, true)), (0, edit)), fields));
        var version = typeof(MainWindow).Assembly.GetCustomAttribute<AssemblyInformationalVersionAttribute>()?
            .InformationalVersion.Split('+')[0];
        var about = Surface(Across((-1, Stack(4, Label("FLY · Windows", 15, Ink, true),
            Label($"v{version}", 13, Muted))), (0, Command("检查更新", CheckRelease))));
        var form = Stack(12, provider, general, advanced, about);
        form.Margin = new(0, 0, 6, 6);
        var scroll = new ScrollViewer { Content = form, HorizontalScrollMode = ScrollMode.Disabled,
            HorizontalScrollBarVisibility = ScrollBarVisibility.Disabled };
        var exit = Tap(Label("退出 FLY", 14, Muted), "停止加速并退出 FLY", Quit);
        save = Command("保存设置", SaveSettings);
        save.MinWidth = 116;
        var footer = Across((0, exit), (-1, new Grid()), (0, save));
        footer.Margin = new(0, 12, 0, 0);
        view = Interior("设置", scroll, bottom: footer);
        return view;

        async void PickNodes()
        {
            choose.IsEnabled = save.IsEnabled = false;
            try
            {
                var picker = new FileOpenPicker { FileTypeFilter = { ".yaml", ".yml" } };
                InitializeWithWindow.Initialize(picker, handle);
                var file = await picker.PickSingleFileAsync();
                if (file == null || page != view || quitting) return;
                string filePath = file.Path;
                var body = await Task.Run(() => ReadProvider(filePath), lifetime.Token);
                if (page != view || quitting) return;
                candidate = body;
                status.Text = $"待导入 · {file.Name}";
            }
            catch (InvalidDataException error) { if (!quitting) ReportError(error); }
            catch (Exception) { if (!quitting) Message("无法读取节点文件，请选择本机可访问的 YAML 文件。", true); }
            finally { choose.IsEnabled = save.IsEnabled = true; }
        }

        async void SaveSettings()
        {
            if (!save.IsEnabled) return;
            save.IsEnabled = scroll.IsEnabled = false;
            try
            {
                bool useLinks = modes.SelectedIndex == 0;
                var subscriptions = ReadUrls();
                if (useLinks && subscriptions.Length == 0)
                {
                    UpdatePrivacy(true);
                    throw new ArgumentException("请至少填写一条订阅链接，或选择本地 YAML。");
                }
                if (!int.TryParse(port.Text, out int control) || control is < 1024 or > 65535)
                    throw new ArgumentException("控制端口范围为 1024 至 65535。");
                if (!int.TryParse(timeout.Text, out int millis) || millis is < 1000 or > 30000)
                    throw new ArgumentException("测速超时范围为 1000 至 30000 毫秒。");
                var keys = keywords.Text.Split([',', '，', ';', '；'], StringSplitOptions.TrimEntries |
                    StringSplitOptions.RemoveEmptyEntries).Distinct(StringComparer.OrdinalIgnoreCase).ToArray();
                if (keys.Length == 0 || keys.Any(s => s.Length < 2))
                    throw new ArgumentException("请填写日本节点关键词，每项至少两个字符。");
                var next = options with { CloseToTray = close.IsOn, SubscriptionMode = useLinks,
                    SubscriptionUrls = subscriptions, Port = control, TimeoutMs = millis,
                    ProbeUrl = probe.Text.Trim(), Keywords = keys };
                bool changed = useLinks != options.SubscriptionMode || !subscriptions.SequenceEqual(options.SubscriptionUrls) ||
                    control != options.Port || millis != options.TimeoutMs || next.ProbeUrl != options.ProbeUrl ||
                    !keys.SequenceEqual(options.Keywords);
                if (!useLinks && candidate != null)
                {
                    if (!await Confirm("导入节点文件？", "将替换 private 文件夹中的 nodes.yaml。选中的源文件不会被修改。", "确认替换"))
                        return;
                    if (quitting || page != view) return;
                    await SaveWithProviderAsync(nodes, candidate, next, view);
                }
                else model.Save(next, changed);
                if (quitting || page != view) return;
                Go(Screen.Home);
                Message(model.Pending ? "设置已保存，重新应用后生效。" : "设置已保存。");
            }
            catch (Exception error) { if (!quitting) ReportError(error); }
            finally { save.IsEnabled = scroll.IsEnabled = true; }
        }
    }

    static string ReadProvider(string path)
    {
        using var stream = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read);
        if (stream.Length > 16 * 1024 * 1024) throw new InvalidDataException("节点文件不能超过 16 MB。");
        using var reader = new StreamReader(stream, new UTF8Encoding(false, true), detectEncodingFromByteOrderMarks: true);
        string text = reader.ReadToEnd().ReplaceLineEndings("\n");
        if (text.Contains('\0') || !Regex.IsMatch(text, """(?m)^\s*["']?proxies["']?\s*:""") ||
            !Regex.IsMatch(text, """(?m)(?:^\s*-\s*|[{,]\s*|^\s+)["']?name["']?\s*:"""))
            throw new InvalidDataException("未找到有效的 proxies 节点列表，请检查 YAML 文件。");
        return text;
    }

    async Task SaveWithProviderAsync(string path, string body, Options next, Grid expectedPage)
    {
        if (File.GetAttributes(Path.GetDirectoryName(path)!).HasFlag(FileAttributes.ReparsePoint) ||
            (File.Exists(path) && File.GetAttributes(path).HasFlag(FileAttributes.ReparsePoint)))
            throw new InvalidDataException("本地节点目录或文件不能使用符号链接或联接点。");
        var staging = $"{path}.{Guid.NewGuid():N}.tmp";
        var backup = staging + ".bak";
        try
        {
            await using (var stream = new FileStream(staging, FileMode.CreateNew, FileAccess.Write,
                FileShare.None, 8192, FileOptions.Asynchronous))
                await stream.WriteAsync(Encoding.UTF8.GetBytes(body), lifetime.Token);
            if (quitting || page != expectedPage) return;
            bool exists = File.Exists(path);
            if (exists) File.Replace(staging, path, backup);
            else File.Move(staging, path);
            try { model.Save(next); }
            catch
            {
                if (exists) File.Move(backup, path, true);
                else File.Delete(path);
                throw;
            }
            if (exists) File.Delete(backup);
        }
        finally { File.Delete(staging); }
    }
}
