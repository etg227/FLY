using System.Net;
using System.Net.Http.Headers;
using System.Text;
using System.Text.Json;

namespace Fly.Core;

/// <summary>One authenticated, loopback-only Mihomo client per FLY session.</summary>
public sealed partial class Controller : IDisposable
{
    private const string Group = "FLY-JP";
    private const string GroupPath = "proxies/" + Group;
    private readonly SessionRequest _request;
    private readonly HttpClient _client;
    private readonly Action<string> _log;

    public Controller(SessionRequest request, string secret, Action<string> log)
    {
        if (string.IsNullOrWhiteSpace(secret) || secret.Any(char.IsControl))
            throw new InvalidOperationException("内核认证参数无效。");
        _request = request;
        _log = log;
        _client = new HttpClient(new SocketsHttpHandler
        {
            UseProxy = false,
            AllowAutoRedirect = false,
            UseCookies = false
        })
        {
            BaseAddress = new Uri($"http://127.0.0.1:{request.Options.Port}/"),
            MaxResponseContentBufferSize = 16 * 1024 * 1024,
            Timeout = Timeout.InfiniteTimeSpan
        };
        _client.DefaultRequestHeaders.Authorization = new AuthenticationHeaderValue("Bearer", secret);
    }

    public void Dispose() => _client.Dispose();

    private static JsonElement Field(JsonElement value, string key) =>
        value.ValueKind == JsonValueKind.Object && value.TryGetProperty(key, out var field) ? field : default;

    private static string? Text(JsonElement value) =>
        value.ValueKind == JsonValueKind.String ? value.GetString() : null;

    // Never include response bodies, request paths, credentials or raw HTTP exceptions in diagnostics.
    private async Task<JsonElement> RequestAsync(string path, CancellationToken token,
        int timeoutMs = 5000, string? select = null, bool allowMissing = false)
    {
        using var deadline = CancellationTokenSource.CreateLinkedTokenSource(token);
        deadline.CancelAfter(timeoutMs);
        try
        {
            using var request = new HttpRequestMessage(select == null ? HttpMethod.Get : HttpMethod.Put, path);
            if (select != null)
                request.Content = new StringContent(JsonSerializer.Serialize(new { name = select }),
                    Encoding.UTF8, "application/json");
            using var response = await _client.SendAsync(request, deadline.Token).ConfigureAwait(false);
            if (allowMissing && response.StatusCode == HttpStatusCode.NotFound) return default;
            if (!response.IsSuccessStatusCode)
                throw new InvalidOperationException($"内核接口返回错误（HTTP {(int)response.StatusCode}）。");
            if (select != null) return default;

            var bytes = await response.Content.ReadAsByteArrayAsync(deadline.Token).ConfigureAwait(false);
            var value = JsonSerializer.Deserialize<JsonElement>(bytes);
            if (value.ValueKind != JsonValueKind.Object) throw new JsonException();
            return value;
        }
        catch (Exception ex) when (ex is HttpRequestException or IOException or JsonException
                                   or OperationCanceledException or UriFormatException or ObjectDisposedException)
        {
            token.ThrowIfCancellationRequested();
            throw new InvalidOperationException("内核接口无响应或数据无效。");
        }
    }

    public async Task WaitReadyAsync(CancellationToken token)
    {
        using var deadline = CancellationTokenSource.CreateLinkedTokenSource(token);
        deadline.CancelAfter(TimeSpan.FromSeconds(20));
        try
        {
            while (true)
            {
                JsonElement config;
                try { config = await RequestAsync("configs", deadline.Token, 700).ConfigureAwait(false); }
                catch (InvalidOperationException)
                {
                    await Task.Delay(200, deadline.Token).ConfigureAwait(false);
                    continue;
                }
                var tun = Field(config, "tun");
                var hijack = Field(tun, "dns-hijack");
                string[] ports = ["port", "mixed-port", "socks-port", "redir-port", "tproxy-port"];
                if (Text(Field(config, "mode")) != "rule"
                    || Field(tun, "enable").ValueKind != JsonValueKind.True
                    || Field(tun, "auto-route").ValueKind != JsonValueKind.True
                    || Field(tun, "strict-route").ValueKind == JsonValueKind.True
                    || Text(Field(tun, "dns-mode")) != "disabled"
                    || (hijack.ValueKind is not (JsonValueKind.Null or JsonValueKind.Undefined)
                        && (hijack.ValueKind != JsonValueKind.Array || hijack.GetArrayLength() != 0))
                    || Field(Field(config, "dns"), "enable").ValueKind == JsonValueKind.True
                    || Field(config, "allow-lan").ValueKind == JsonValueKind.True
                    || ports.Any(port => Field(config, port) is { ValueKind: not JsonValueKind.Undefined } p
                        && (p.ValueKind != JsonValueKind.Number || !p.TryGetInt32(out int n) || n != 0)))
                    throw new InvalidOperationException("内核的 TUN、DNS 或监听端口与分流配置不符。");
                return;
            }
        }
        catch (OperationCanceledException) when (!token.IsCancellationRequested)
        {
            throw new InvalidOperationException("等待内核就绪超时，请检查控制端口。");
        }
    }

    private async Task CommitAsync(string name, CancellationToken token)
    {
        await RequestAsync(GroupPath, token, select: name).ConfigureAwait(false);
        var group = await RequestAsync(GroupPath, token).ConfigureAwait(false);
        if (Text(Field(group, "now")) != name)
            throw new InvalidOperationException("无法确认内核已采用所选节点。");
    }

    private async Task<Dictionary<string, string>> ProvidersAsync(CancellationToken token)
    {
        // Subscription nodes live under their provider, while inline nodes use /proxies.
        Dictionary<string, string> lookup = new(StringComparer.Ordinal);
        var data = await RequestAsync("providers/proxies", token, allowMissing: true).ConfigureAwait(false);
        var providers = Field(data, "providers");
        if (providers.ValueKind != JsonValueKind.Object) return lookup;
        foreach (var provider in providers.EnumerateObject())
        {
            if (provider.Name is "" or "." or "..") continue;
            var proxies = Field(provider.Value, "proxies");
            if (proxies.ValueKind != JsonValueKind.Array) continue;
            foreach (var proxy in proxies.EnumerateArray())
                if (Text(Field(proxy, "name")) is string name)
                    lookup.TryAdd(name, provider.Name);
        }
        return lookup;
    }

    private async Task<int?> ProbeAsync(string name, string? provider, string target, CancellationToken token)
    {
        var node = Uri.EscapeDataString(name);
        int timeout = Math.Clamp(_request.Options.TimeoutMs, 1000, 30000);
        var query = $"?url={Uri.EscapeDataString(target)}&timeout={timeout}";
        JsonElement result = default;
        try
        {
            if (provider != null)
                result = await RequestAsync(
                    $"providers/proxies/{Uri.EscapeDataString(provider)}/{node}/healthcheck{query}",
                    token, timeout + 3000, allowMissing: true).ConfigureAwait(false);
            if (result.ValueKind == JsonValueKind.Undefined)
                result = await RequestAsync($"proxies/{node}/delay{query}", token, timeout + 3000)
                    .ConfigureAwait(false);
        }
        catch (InvalidOperationException) { return null; }
        var delay = Field(result, "delay");
        return delay.ValueKind == JsonValueKind.Number && delay.TryGetInt32(out int ms) && ms > 0 ? ms : null;
    }
}
