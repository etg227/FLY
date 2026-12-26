using Fly.Core;
using System.Diagnostics;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Text.Json;

public static class ControllerChecks
{
    private const string Probe = "http://probe.invalid/a";
    private const string Secret = "tests-only";
    private static SessionRequest Fixture(int port, string root = "") => new(root,
        [new Rule("spotify", "Spotify", true, ["Spotify.exe"], [], [Probe])],
        new Options(port, 1500, "http://unrelated.invalid/", ["Japan", "JP"], new(), true, ["spotify"], [], false, []));

    private static void Require(bool success, string reason)
    {
        if (!success) throw new Exception(reason);
    }

    private static async Task FailsAsync(Func<Task> call)
    {
        try { await call(); }
        catch (InvalidOperationException e)
        {
            Require(!e.ToString().Contains(Secret), "Controller error exposed secret");
            return;
        }
        throw new Exception("Expected controller to reject unsafe or unavailable route");
    }

    public static async Task RunAsync()
    {
        string current = "REJECT";
        bool badDns = false, online = true;
        int snapshots = 0, badProbes = 0, jp2Delay = 100;
        bool unableToPause = false;
        var log = new List<string>();
        using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(15));
        var ct = timeout.Token;
        (int, string) Handle(string path, string body)
        {
            switch (path)
            {
                case "GET /configs":
                    return (200, $$"""
                        {"mode":"rule","tun":{"enable":true,"auto-route":true,"strict-route":false,
                        "dns-mode":"disabled","dns-hijack":{{(badDns ? "[\"any:53\"]" : "[]")}} } }
                        """);
                case "GET /proxies/FLY-JP":
                    return (200, JsonSerializer.Serialize(new { now = current,
                        all = new[] { "REJECT", "DIRECT", "Japan 1", "JP2", "JP traffic", "US1", "XJP0" } }));
                case "PUT /proxies/FLY-JP":
                    var choice = JsonSerializer.Deserialize<JsonElement>(body).GetProperty("name").GetString()!;
                    if (unableToPause && choice == "REJECT") return (503, Secret);
                    current = choice;
                    return (204, "");
                case "GET /providers/proxies":
                    return (200, """{"providers":{"USER":{"proxies":[{"name":"Japan 1"},{"name":"JP2"}]}}}""");
                case "GET /logs?level=warning":
                    return (200, string.Concat(Enumerable.Repeat(
                        "{\"payload\":\"[TCP] dial FLY-JP (match) error: tests-only\"}\n", 5)));
                case "GET /connections":
                    return (200, ++snapshots switch
                    {
                        1 => """
                            {"downloadTotal":50,"uploadTotal":5,"connections":[
                              {"id":"p","chains":["JP2","FLY-JP"],"download":30,"upload":5,
                               "metadata":{"network":"tcp","process":"chrome.exe","host":"spotify.com"}},
                              {"id":"d","chains":["DIRECT"],"download":20,
                               "metadata":{"network":"tcp","process":"Spotify.exe"}}]}
                            """,
                        2 => """
                            {"downloadTotal":150,"uploadTotal":15,"connections":[
                              {"id":"p","chains":["JP2","FLY-JP"],"download":80,"upload":5},
                              {"id":"s","chains":["FLY-JP"],"download":50,"upload":10,
                               "metadata":{"network":"TCP","processPath":"C:\\Apps\\SPOTIFY.EXE"}}]}
                            """,
                        _ => """{"downloadTotal":150,"uploadTotal":15,"connections":[]}"""
                    });
            }
            var endpoint = Uri.UnescapeDataString(path);
            if (endpoint == $"GET /providers/proxies/USER/Japan 1/healthcheck?url={Probe}&timeout=1500")
                return online ? (200, """{"delay":200}""") : (504, Secret);
            if (endpoint == $"GET /providers/proxies/USER/JP2/healthcheck?url={Probe}&timeout=1500")
                return online ? (200, JsonSerializer.Serialize(new { delay = jp2Delay })) : (504, Secret);
            badProbes++;
            return (404, Secret);
        }

        await using var fixture = new Stub(Handle);
        using var controller = new Controller(Fixture(fixture.Port), Secret, log.Add);
        await controller.WaitReadyAsync(ct);
        badDns = true;
        await FailsAsync(() => controller.WaitReadyAsync(ct));
        Require((await controller.SelectAsync(ct)).Name == "JP2" && current == "JP2", "Choose fastest");
        Require((await controller.SwitchAsync(ct)).Name == "Japan 1", "Manual switch");
        online = false;
        await FailsAsync(() => controller.SwitchAsync(ct));
        Require(current == "Japan 1", "Manual failure changed live route");

        async Task BurstAsync(string? expected)
        {
            using var stop = CancellationTokenSource.CreateLinkedTokenSource(ct);
            bool changed = false;
            try
            {
                await controller.WatchAsync(node =>
                {
                    changed = node?.Name == expected && current == (expected ?? "REJECT");
                    stop.Cancel();
                }, stop.Token);
            }
            catch (OperationCanceledException) when (stop.IsCancellationRequested) { }
            Require(changed, "Dial burst did not trigger expected failover");
        }
        await BurstAsync(null);
        online = true;
        await BurstAsync("JP2");
        await BurstAsync("Japan 1");
        jp2Delay = 180; // improvement is 20 ms, but only 10 percent
        await controller.CheckRoutesAsync(false, _ => { }, ct);
        Require(current == "Japan 1", "Periodic check switched on jitter");
        jp2Delay = 165;
        await controller.CheckRoutesAsync(false, _ => { }, ct);
        Require(current == "JP2", "Periodic check missed significantly faster route");
        unableToPause = true;
        online = false;
        await FailsAsync(() => controller.CheckRoutesAsync(false,
            _ => throw new Exception("Published an unconfirmed pause"), ct));
        Require(badProbes == 0, "Unselected probe, keyword or provider used");
        Require(log.All(line => !line.Contains(Secret)), "Logs contain private data");
        var first = await controller.ReadTrafficAsync(ct);
        Require(first == new Traffic(0, 0, 35, 20, false), "Misattributed Spotify or DIRECT");
        var second = await controller.ReadTrafficAsync(ct);
        Require(second is { ProxiedBytes: 145, DirectBytes: 20, SpotifyReceived: true,
            DownloadSpeed: > 0, UploadSpeed: > 0 }, "Connection deltas or process matching failed");
        Require(await controller.ReadTrafficAsync(ct) == new Traffic(0, 0, 145, 20, true),
            "Dropped or counted closed connection twice");

        if (Environment.GetEnvironmentVariable("FLY_TEST_MIHOMO") is { Length: > 0 } path)
            await CheckLiveAsync(Path.GetFullPath(path));
    }

    // Opt-in, loopback-only: never enable TUN, forward a connection or contact a real service.
    private static async Task CheckLiveAsync(string path)
    {
        using var timeout = new CancellationTokenSource(TimeSpan.FromSeconds(25));
        var token = timeout.Token;
        await using var slow = new Stub(null, 300);
        await using var fast = new Stub(null, 25);
        var port = new TcpListener(IPAddress.Loopback, 0);
        port.Start();
        string root = Directory.CreateTempSubdirectory("fly-controller-").FullName;
        var request = Fixture(((IPEndPoint)port.LocalEndpoint).Port, root);
        port.Stop();
        try
        {
            Directory.CreateDirectory(Path.Combine(root, "private"));
            await File.WriteAllTextAsync(Path.Combine(root, "private", "nodes.yaml"), $$"""
                proxies:
                  - {name: JP1, type: http, server: 127.0.0.1, port: {{slow.Port}}}
                  - {name: JP2, type: http, server: 127.0.0.1, port: {{fast.Port}}}
                  - {name: JapanDirect, type: direct}
                """, token);
            var secret = Guid.NewGuid().ToString("N");
            var config = await RuleCompiler.BuildAsync(request, root, secret, token);
            const string tun = "tun:\n  enable: true";
            Require(config.Contains(tun), "Unrecognized TUN config, refusing to run");
            config = config.Replace(tun, "tun:\n  enable: false")
                .Replace("https://www.gstatic.com/generate_204", Probe);
            await File.WriteAllTextAsync(Path.Combine(root, "config.yaml"), config, token);
            using var core = Process.Start(new ProcessStartInfo(path)
            {
                UseShellExecute = false, CreateNoWindow = true, ArgumentList = { "-d", root }
            })!;
            try
            {
                using var controller = new Controller(request, secret, _ => { });
                await FailsAsync(() => controller.WaitReadyAsync(token)); // TUN disabled
                Require(!core.HasExited, "Test core exited prematurely");
                Require((await controller.SelectAsync(token)).Name == "JP2", "Mihomo fastest route");
                Require((await controller.SwitchAsync(token)).Name == "JP1", "Mihomo manual switch");
                _ = await controller.ReadTrafficAsync(token);
                slow.Online = fast.Online = false;
                bool paused = false;
                await controller.CheckRoutesAsync(false, node => paused = node == null, token);
                Require(paused, "Mihomo did not pause the group on failure");
                fast.Online = true;
                bool restored = false;
                await controller.CheckRoutesAsync(false, node => restored = node?.Name == "JP2", token);
                Require(restored, "Mihomo did not restore after reconnection");
                Console.WriteLine("Mihomo local selection, switch, counters, pause and recovery passed");
            }
            finally
            {
                if (!core.HasExited) core.Kill();
                await core.WaitForExitAsync();
            }
        }
        finally { await TestDirectory.CleanupAsync(root); }
    }

    private sealed class Stub : IAsyncDisposable
    {
        private readonly TcpListener _listener = new(IPAddress.Loopback, 0);
        private readonly CancellationTokenSource _quit = new();
        private readonly Task _server;
        public volatile bool Online = true;
        public int Port => ((IPEndPoint)_listener.LocalEndpoint).Port;

        public Stub(Func<string, string, (int Status, string Body)>? handle, int latency = 0)
        {
            _listener.Start();
            _server = ServeAsync(handle, latency, _quit.Token);
        }

        private async Task ServeAsync(Func<string, string, (int, string)>? handle, int latency, CancellationToken ct)
        {
            while (!ct.IsCancellationRequested)
            {
                using var client = await _listener.AcceptTcpClientAsync(ct);
                await using var stream = client.GetStream();
                using var reader = new StreamReader(stream, Encoding.ASCII);
                var start = await reader.ReadLineAsync(ct);
                if (start is null) continue;
                bool authenticated = false;
                int length = 0;
                while (await reader.ReadLineAsync(ct) is { Length: > 0 } line)
                {
                    if (line == $"Authorization: Bearer {Secret}") authenticated = true;
                    if (line.StartsWith("Content-Length:", StringComparison.OrdinalIgnoreCase))
                        length = int.Parse(line.Split(':')[1]);
                }
                var request = new char[length];
                if (length > 0) await reader.ReadBlockAsync(request, ct);
                (int status, string body) = (204, "");
                if (handle != null)
                {
                    Require(authenticated, "Missing controller authentication");
                    (status, body) = handle(start[..start.LastIndexOf(' ')], new string(request));
                }
                else if (Online && start.StartsWith("CONNECT probe.invalid:80 ", StringComparison.Ordinal))
                {
                    await stream.WriteAsync("HTTP/1.1 200 OK\r\n\r\n"u8.ToArray(), ct);
                    // The core's unified-delay option sends a second HEAD over the same tunnel.
                    for (int i = 0; i < 2; i++)
                    {
                        while (await reader.ReadLineAsync(ct) is { Length: > 0 }) { }
                        await Task.Delay(latency, ct);
                        await stream.WriteAsync("HTTP/1.1 204 No Content\r\nContent-Length: 0\r\n\r\n"u8.ToArray(), ct);
                    }
                    continue;
                }
                else status = 502;
                string headers = $"HTTP/1.1 {status} Stub\r\nContent-Length: {Encoding.UTF8.GetByteCount(body)}\r\nConnection: close\r\n\r\n";
                await stream.WriteAsync(Encoding.UTF8.GetBytes(headers + body), ct);
            }
        }

        public async ValueTask DisposeAsync()
        {
            _quit.Cancel();
            _listener.Stop();
            try { await _server; }
            catch (OperationCanceledException) { }
            finally { _quit.Dispose(); }
        }
    }
}
