using System.Collections.Concurrent;
using System.Diagnostics;
using System.Text.Json;
using System.Text.RegularExpressions;

namespace Fly.Core;

public sealed partial class Controller
{
    private readonly SemaphoreSlim _selection = new(1, 1);
    private readonly SemaphoreSlim _urgent = new(0, 1);
    private bool _paused;
    private int _cursor;
    private static readonly string[] Exclude = ["traffic", "expire", "expiry", "reset", "remaining",
        "剩余", "流量", "到期", "套餐", "官网", "公告"];

    private bool Candidate(string name)
    {
        string lower = name.ToLowerInvariant();
        if (lower is "" or "." or ".." or "direct" or "reject" or "reject-drop" or "pass" or "compatible" or "global"
            || Exclude.Any(word => lower.Contains(word, StringComparison.Ordinal))) return false;
        return _request.Options.Keywords.Any(value =>
        {
            string key = value.Trim().ToLowerInvariant();
            return key == "jp" ? Regex.IsMatch(lower, @"(^|[^a-z])jp([^a-z]|$)")
                : key.Length >= 2 && lower.Contains(key, StringComparison.Ordinal);
        });
    }

    private async Task<(string Current, string[] Names)> CandidatesAsync(CancellationToken token)
    {
        var group = await RequestAsync(GroupPath, token).ConfigureAwait(false);
        var all = Field(group, "all");
        if (all.ValueKind != JsonValueKind.Array || Text(Field(group, "now")) is not string current)
            throw new InvalidOperationException("内核没有返回有效的日本节点组。");
        var names = all.EnumerateArray().Select(Text).OfType<string>().Where(Candidate).Distinct().ToArray();
        return (current, names);
    }

    private string[] Targets()
    {
        var urls = _request.Rules.Where(r => !r.Custom).SelectMany(r => r.ProbeUrls)
            .Where(u => !string.IsNullOrWhiteSpace(u)).Distinct().ToArray();
        // One service needs a real response from its own probe. With several services
        // a single site outage must not force every healthy route into REJECT.
        if (_request.Rules.Length == 1 && urls.Length == 1) return urls;
        var primary = _request.Options.ProbeUrl;
        return urls.FirstOrDefault(u => u != primary) is string fallback ? [primary, fallback] : [primary];
    }

    private enum Reason { Start, Manual, Periodic, Urgent }

    private async Task<NodeResult?> MeasureAsync(string[] names, string current, Reason reason,
        CancellationToken token)
    {
        var providers = await ProvidersAsync(token).ConfigureAwait(false);
        var targets = Targets();
        using var deadline = CancellationTokenSource.CreateLinkedTokenSource(token);
        deadline.CancelAfter(TimeSpan.FromSeconds(35));
        var parallel = new ParallelOptions { MaxDegreeOfParallelism = 6, CancellationToken = deadline.Token };
        var healthy = new ConcurrentDictionary<string, int>();

        async ValueTask Measure(string name, CancellationToken ct)
        {
            foreach (var target in targets)
                if (await ProbeAsync(name, providers.GetValueOrDefault(name), target, ct).ConfigureAwait(false)
                    is int delay)
                {
                    healthy[name] = delay;
                    break;
                }
        }

        try
        {
            if (reason == Reason.Start)
                await Parallel.ForEachAsync(names, parallel, Measure).ConfigureAwait(false);
            else if (reason == Reason.Manual)
            {
                int next = Array.IndexOf(names, current) + 1;
                foreach (var name in names.Skip(next).Concat(names.Take(next)).Where(n => n != current))
                {
                    await Measure(name, deadline.Token).ConfigureAwait(false);
                    if (healthy.ContainsKey(name)) break;
                }
            }
            else
            {
                // Probe the active route and five rotating alternatives. Search farther
                // only on failure or when a burst of real dials calls for another route.
                var others = names.Where(n => n != current).ToArray();
                int offset = _cursor % Math.Max(1, others.Length);
                _cursor = offset + 5;
                var ordered = names.Where(n => n == current)
                    .Concat(others.Skip(offset)).Concat(others.Take(offset));
                int batchSize = names.Contains(current) ? 6 : 5;
                foreach (var batch in ordered.Chunk(batchSize))
                {
                    await Parallel.ForEachAsync(batch, parallel, Measure).ConfigureAwait(false);
                    if (healthy.Keys.Any(n => reason != Reason.Urgent || n != current)) break;
                }
            }
        }
        catch (OperationCanceledException) when (deadline.IsCancellationRequested)
        {
            token.ThrowIfCancellationRequested(); // keep completed probes only on the overall timeout
        }

        if (reason == Reason.Start) _log($"日本节点测速通过 {healthy.Count} / {names.Length}。");
        if (reason == Reason.Urgent && healthy.Count > 1) healthy.TryRemove(current, out _);
        var best = healthy.OrderBy(p => p.Value).ThenBy(p => p.Key, StringComparer.Ordinal).FirstOrDefault();
        if (best.Key == null) return null;
        if (reason == Reason.Periodic && healthy.TryGetValue(current, out int active)
            && (active - best.Value < 20 || (active - best.Value) * 100L < active * 15L))
            return new NodeResult(current, active);
        return new NodeResult(best.Key, best.Value);
    }

    public Task<NodeResult> SelectAsync(CancellationToken token) => SelectAsync(Reason.Start, token);
    public Task<NodeResult> SwitchAsync(CancellationToken token) => SelectAsync(Reason.Manual, token);

    private async Task<NodeResult> SelectAsync(Reason reason, CancellationToken token)
    {
        await _selection.WaitAsync(token).ConfigureAwait(false);
        try
        {
            var waiting = Stopwatch.StartNew();
            while (true)
            {
                var (current, names) = await CandidatesAsync(token).ConfigureAwait(false);
                // A previous run's selection must never be used before it passes a probe.
                if (reason == Reason.Start && current != "REJECT")
                    await CommitAsync("REJECT", token).ConfigureAwait(false);
                if (reason == Reason.Start && names.Length == 0)
                {
                    if (waiting.Elapsed >= TimeSpan.FromSeconds(20))
                        throw new InvalidOperationException("订阅中没有可用的日本节点，请检查节点和关键词。");
                    await Task.Delay(500, token).ConfigureAwait(false);
                    continue;
                }
                var best = await MeasureAsync(names, current, reason, token).ConfigureAwait(false);
                if (best == null)
                    throw new InvalidOperationException(reason == Reason.Start
                        ? "日本节点均未通过测速，加速未启动。" : "没有可切换的健康日本节点，当前节点保持不变。");
                await CommitAsync(best.Name, token).ConfigureAwait(false);
                _paused = false;
                return best;
            }
        }
        finally { _selection.Release(); }
    }

    public async Task WatchAsync(Action<NodeResult?> changed, CancellationToken token)
    {
        using var lifetime = CancellationTokenSource.CreateLinkedTokenSource(token);
        var errors = MonitorDialsAsync(lifetime.Token);
        try
        {
            while (true)
            {
                bool urgent = await _urgent.WaitAsync(TimeSpan.FromSeconds(60), token).ConfigureAwait(false);
                await CheckRoutesAsync(urgent, changed, token).ConfigureAwait(false);
            }
        }
        finally
        {
            lifetime.Cancel();
            try { await errors.ConfigureAwait(false); }
            catch (OperationCanceledException) when (lifetime.IsCancellationRequested) { }
        }
    }

    internal async Task CheckRoutesAsync(bool urgent, Action<NodeResult?> changed, CancellationToken token)
    {
        await _selection.WaitAsync(token).ConfigureAwait(false);
        try
        {
            NodeResult? result;
            try
            {
                var (current, names) = await CandidatesAsync(token).ConfigureAwait(false);
                result = await MeasureAsync(names, current, urgent ? Reason.Urgent : Reason.Periodic,
                    token).ConfigureAwait(false);
                if (result != null && result.Name != current)
                    await CommitAsync(result.Name, token).ConfigureAwait(false);
            }
            catch (InvalidOperationException) { result = null; }

            // Pause only the group, never fall through to DIRECT. If we can't
            // verify REJECT, propagate the failure so the engine stops the core.
            if (result == null)
            {
                await CommitAsync("REJECT", token).ConfigureAwait(false);
                if (_paused) return;
                _log("暂无可用节点，已暂停规则内的新连接，其他流量照常直连。");
            }
            else if (_paused) _log("日本节点已恢复，继续加速。");
            _paused = result == null;
            if (!token.IsCancellationRequested) changed(result);
        }
        finally { _selection.Release(); }
    }

    private async Task MonitorDialsAsync(CancellationToken token)
    {
        // /logs contains private destinations. Only retain failure timestamps.
        var failures = new Queue<long>();
        long? last = null;
        while (!token.IsCancellationRequested)
        {
            try
            {
                using var response = await _client.GetAsync("logs?level=warning", HttpCompletionOption.ResponseHeadersRead,
                    token).ConfigureAwait(false);
                response.EnsureSuccessStatusCode();
                await using var stream = await response.Content.ReadAsStreamAsync(token).ConfigureAwait(false);
                using var reader = new StreamReader(stream);
                while (await reader.ReadLineAsync(token).ConfigureAwait(false) is string line)
                {
                    var entry = JsonSerializer.Deserialize<JsonElement>(line);
                    if (Text(Field(entry, "payload")) is not string message
                        || !message.Contains("dial " + Group + " ", StringComparison.Ordinal)
                        || !message.Contains("error:", StringComparison.Ordinal)) continue;
                    var now = Stopwatch.GetTimestamp();
                    failures.Enqueue(now);
                    if (failures.Count > 5) failures.Dequeue();
                    if (failures.Count < 5 || Stopwatch.GetElapsedTime(failures.Peek(), now).TotalSeconds >= 20
                        || (last.HasValue && Stopwatch.GetElapsedTime(last.Value, now).TotalSeconds < 15)) continue;
                    last = now;
                    failures.Clear();
                    if (_urgent.CurrentCount == 0) _urgent.Release();
                }
            }
            catch (Exception ex) when (ex is IOException or HttpRequestException or JsonException)
            {
                // Progress does not depend on the warning stream. Retry while periodic probes continue.
            }
            await Task.Delay(2000, token).ConfigureAwait(false);
        }
    }
}
