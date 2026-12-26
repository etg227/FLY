namespace Fly.Core;

public enum SessionState { Idle, Starting, Running, Recovering, Stopping }

/// <summary>All state transitions are serialized on the UI dispatcher. A cancelled
/// session cannot revive the connection indicator with a late probe result.</summary>
public sealed class Dashboard
{
    readonly string root;
    readonly Action<Action> dispatch;
    readonly Configuration config;
    readonly Engine engine;
    readonly Queue<string> entries = new();
    CancellationTokenSource? session;
    Task completion = Task.CompletedTask;
    DateTime started;
    public event Action? Changed;
    public event Action? Sampled;
    public event Action? Logged;
    public Options Settings { get; private set; }
    public Rule[] Rules { get; private set; }
    public Rule[] Selected => Rules.Where(r => Settings.SelectedIds.Contains(r.Id)).ToArray();
    public SessionState State { get; private set; }
    public NodeResult? Node { get; private set; }
    public Traffic Meter { get; private set; } = new(0, 0, 0, 0, false);
    public UsageHistory History { get; }
    public bool Active => session != null;
    public bool Pending { get; private set; }
    public bool Switching { get; private set; }
    public string? Error { get; private set; }
    public string LogText => string.Join(Environment.NewLine, entries);
    public TimeSpan Elapsed => started == default ? TimeSpan.Zero : DateTime.UtcNow - started;

    public Dashboard(string dataRoot, string ruleDirectory, Action<Action> dispatch)
    {
        this.dispatch = dispatch;
        root = dataRoot;
        config = new(dataRoot, ruleDirectory);
        Settings = config.Load();
        Rules = config.LoadRules();
        Settings = Normalize(Settings);
        History = new(root);
        engine = new(line => dispatch(() => Log(line)));
        Log("已加载分流规则，沿用系统 DNS。");
    }

    Options Normalize(Options value) => value with {
        SelectedIds = Configuration.Selected(value, Rules), KnownIds = Rules.Select(r => r.Id).ToArray()
    };

    public void Log(string message)
    {
        if (entries.Count == 200) entries.Dequeue();
        entries.Enqueue($"{DateTime.Now:HH:mm:ss}   {message}");
        Logged?.Invoke();
    }

    public void ClearLog() { entries.Clear(); Logged?.Invoke(); }

    public void Save(Options value, bool affectsSession = true)
    {
        var normalized = Normalize(value);
        config.Save(normalized);
        Settings = normalized;
        Pending |= Active && affectsSession;
        Error = null;
        Changed?.Invoke();
    }

    public void Select(IEnumerable<string> ids) => Save(Settings with { SelectedIds = ids.Distinct().ToArray() });

    public void Add(string url, string name)
    {
        config.AddWebsite(url, name);
        Rules = config.LoadRules();
        Save(Settings);
    }

    public void Remove(string id)
    {
        config.RemoveWebsite(id);
        Rules = config.LoadRules();
        Save(Settings);
    }

    public void Start()
    {
        if (Active) return;
        var selected = Selected;
        if (selected.Length == 0) throw new InvalidOperationException("请先选择要加速的应用或网站。");
        if (Settings.SubscriptionMode && Settings.SubscriptionUrls.Length == 0)
            throw new InvalidOperationException("请先在设置中添加订阅。");
        var current = session = new();
        Pending = false;
        Error = null;
        Meter = new(0, 0, 0, 0, false);
        History.BeginSession();
        State = SessionState.Starting;
        Log("正在启动内核，等待 Windows 授权和节点检测。");
        completion = ObserveAsync(new(root, selected, Settings), current);
        Changed?.Invoke();
    }

    void SetNode(NodeResult? value)
    {
        if (started == default && value != null) started = DateTime.UtcNow;
        Node = value;
        State = value == null ? SessionState.Recovering : SessionState.Running;
        Changed?.Invoke();
    }

    async Task ObserveAsync(SessionRequest request, CancellationTokenSource current)
    {
        void Post(Action change) => dispatch(() => {
            if (session == current && !current.IsCancellationRequested) change();
        });
        try
        {
            await engine.RunAsync(request, value => Post(() => SetNode(value)), value => Post(() => {
                Meter = value;
                History.Sample(value);
                Sampled?.Invoke();
            }), current.Token);
        }
        catch (OperationCanceledException) when (current.IsCancellationRequested) { }
        catch (Exception e)
        {
            Error = e is InvalidOperationException ? e.Message : "会话意外中断，请检查节点来源。";
            Log(Error);
        }
        finally
        {
            session = null;
            current.Dispose();
            Node = null;
            started = default;
            Switching = Pending = false;
            State = SessionState.Idle;
            Meter = Meter with { DownloadSpeed = 0, UploadSpeed = 0 };
            try { History.Flush(); } catch (IOException) { Log("保存流量记录失败。"); }
            catch (UnauthorizedAccessException) { Log("无法写入流量记录。"); }
            Log("加速会话已结束。");
            Changed?.Invoke();
        }
    }

    public Task StopAsync()
    {
        if (session is { IsCancellationRequested: false } current)
        {
            State = SessionState.Stopping;
            current.Cancel();
            Changed?.Invoke();
        }
        return completion;
    }

    public async Task SwitchAsync()
    {
        if (session is not { } current || State != SessionState.Running || Switching) return;
        Switching = true;
        Changed?.Invoke();
        try
        {
            var result = await engine.SwitchAsync(current.Token);
            if (session == current && !current.IsCancellationRequested) SetNode(result);
        }
        catch (OperationCanceledException) when (current.IsCancellationRequested) { }
        finally
        {
            if (session == current) { Switching = false; Changed?.Invoke(); }
        }
    }
}
