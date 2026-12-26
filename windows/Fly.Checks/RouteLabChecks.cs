using Fly.Core;
using System.Diagnostics;
using System.Net;
using System.Net.Http.Headers;
using System.Net.Security;
using System.Net.Sockets;
using System.Security.Authentication;
using System.Text;
using System.Threading.Channels;

// Offline observation harness. Our two HTTP fixtures record only the CONNECT
// destination and never forward traffic. No external DNS or service is needed.
internal static class RouteLabChecks
{
    const string TestIp = "192.0.2.123";
    static int Port(TcpListener listener) => ((IPEndPoint)listener.LocalEndpoint).Port;
    static TcpListener Listen()
    {
        var listener = new TcpListener(IPAddress.Loopback, 0);
        listener.Start();
        return listener;
    }

    static async Task ServeAsync(TcpListener server, ChannelWriter<string> sink, string name, CancellationToken token)
    {
        try
        {
            while (!token.IsCancellationRequested)
            {
                using var client = await server.AcceptTcpClientAsync(token);
                using var reader = new StreamReader(client.GetStream(), Encoding.ASCII);
                var line = await reader.ReadLineAsync(token);
                if (line is null) continue;
                while (await reader.ReadLineAsync(token) is { Length: > 0 }) { }
                if (line.Contains(TestIp) || line.Contains(":443 "))
                    sink.TryWrite(name + " " + line.Split(' ')[1]);
                await client.GetStream().WriteAsync("HTTP/1.1 200 Connection Established\r\nContent-Length: 0\r\n\r\n"u8.ToArray(), token);
            }
        }
        catch (OperationCanceledException) when (token.IsCancellationRequested) { }
    }

    static async Task ClientAsync(int port, string sni, CancellationToken token)
    {
        using var client = new TcpClient();
        await client.ConnectAsync(IPAddress.Loopback, port, token);
        var stream = client.GetStream();
        {
            await stream.WriteAsync(Encoding.ASCII.GetBytes(
                $"CONNECT {TestIp}:443 HTTP/1.1\r\nHost: {TestIp}:443\r\n\r\n"), token);
            using var reader = new StreamReader(stream, Encoding.ASCII, false, 1024, true);
            if (await reader.ReadLineAsync(token) is not { } first || !first.Contains("200"))
                throw new InvalidDataException("Local test listener did not accept CONNECT");
            while (await reader.ReadLineAsync(token) is { Length: > 0 }) { }
        }
        using var tls = new SslStream(client.GetStream());
        // The test destination never completes TLS. We only need a ClientHello.
        try { await tls.AuthenticateAsClientAsync(new SslClientAuthenticationOptions { TargetHost = sni }, token); }
        catch (Exception ex) when (ex is IOException or AuthenticationException) { }
    }

    public static async Task RunAsync()
    {
        if (Environment.GetEnvironmentVariable("FLY_TEST_MIHOMO") is not { Length: > 0 } core) return;
        Console.WriteLine(OperatingSystem.IsWindows() ? "Matching test client by Windows process name" :
            "Offline domain checks only (TCP instead of process match on non-Windows)");
        foreach (string mode in new[] { "default", "compare-override", "other-app", "google-off" })
            await RunCaseAsync(Path.GetFullPath(core), mode);
    }

    static async Task RunCaseAsync(string executable, string mode)
    {
        using var deadline = new CancellationTokenSource(TimeSpan.FromSeconds(30));
        var token = deadline.Token;
        var folder = Directory.CreateTempSubdirectory("FLY-local-");
        var sink = Channel.CreateUnbounded<string>();
        using var selected = Listen();
        using var unmatched = Listen();
        var a = ServeAsync(selected, sink.Writer, "FLY-JP", token);
        var b = ServeAsync(unmatched, sink.Writer, "UNMATCHED", token);
        try
        {
            var config = new Configuration(folder.FullName, Path.Combine(AppContext.BaseDirectory, "rules"));
            var settings = config.Load();
            int control, port;
            using (var c = Listen())
            using (var m = Listen()) { control = Port(c); port = Port(m); }
            var rules = config.LoadRules();
            var ids = Configuration.Selected(settings, rules).ToHashSet();
            if (!ids.Contains("google")) throw new InvalidDataException("Missing default Google rule");
            if (mode == "google-off") ids.Remove("google");
            var request = new SessionRequest(folder.FullName, rules.Where(x => ids.Contains(x.Id)).ToArray(),
                settings with { Port = control, SelectedIds = ids.ToArray() });
            var path = Path.Combine(folder.FullName, "private", "nodes.yaml");
            await File.WriteAllTextAsync(path, $$"""
                proxies:
                  - {name: JP-Fixture, type: http, server: 127.0.0.1, port: {{Port(selected)}}}
                """, token);
            string key = Guid.NewGuid().ToString("N");
            string yaml = await RuleCompiler.BuildAsync(request, folder.FullName, key, token);
            if (!yaml.Contains("PROCESS-NAME,chrome.exe),(DOMAIN-SUFFIX,google.com)") ||
                !yaml.Contains("dns-mode: disabled") || !yaml.Contains("dns-hijack: []"))
                throw new InvalidDataException("Unexpected routing baseline");
            // Use our test client's true process name in place of one browser
            // slot. Outside the selected group, a second local sink stands in for DIRECT.
            var process = Path.GetFileName(Environment.ProcessPath) ?? throw new InvalidOperationException();
            if (mode != "other-app") yaml = yaml.Replace("PROCESS-NAME,chrome.exe)", $"PROCESS-NAME,{process})");
            yaml = yaml.Replace(",DIRECT", ",UNMATCHED")
                .Replace("https://www.gstatic.com/generate_204", "http://probe.invalid/test")
                .Replace("proxy-providers:", $"proxies:\n  - {{name: UNMATCHED, type: http, server: 127.0.0.1, port: {Port(unmatched)}}}\nproxy-providers:");
            if (mode == "compare-override") yaml = yaml.Replace("override-destination: false", "override-destination: true");
            // Linux sandboxes may deny socket owner lookup. Exercise the
            // suffix half alone there. Always require actual PID matching on Windows.
            if (mode != "other-app" && !OperatingSystem.IsWindows())
                yaml = yaml.Replace("PROCESS-NAME," + process + ")", "NETWORK,tcp)");
            yaml = $"mixed-port: {port}\n" + yaml.Replace("tun:\n  enable: true", "tun:\n  enable: false");
            if (!yaml.Contains("tun:\n  enable: false") || !yaml.Contains("MATCH,UNMATCHED"))
                throw new InvalidOperationException("Refusing an unisolated test");
            await File.WriteAllTextAsync(Path.Combine(folder.FullName, "config.yaml"), yaml, token);
            using var child = Process.Start(new ProcessStartInfo(executable) {
                UseShellExecute = false, CreateNoWindow = true, ArgumentList = { "-d", folder.FullName }
            })!;
            try
            {
                using var http = new HttpClient(new SocketsHttpHandler { UseProxy = false })
                {
                    BaseAddress = new Uri($"http://127.0.0.1:{control}/")
                };
                http.DefaultRequestHeaders.Authorization = new AuthenticationHeaderValue("Bearer", key);
                for (int i = 0; ; i++)
                {
                    if (child.HasExited || i >= 120) throw new InvalidOperationException("Local test core unavailable");
                    try
                    {
                        using var r = await http.PutAsync("proxies/FLY-JP", new StringContent(
                            "{\"name\":\"JP-Fixture\"}", Encoding.UTF8, "application/json"), token);
                        if (r.IsSuccessStatusCode) break;
                    }
                    catch (HttpRequestException) { }
                    await Task.Delay(50, token);
                }
                foreach (var host in new[] { "www.google.com", "mail.google.com", "gemini.google.com", "www.google.com.hk",
                    "accounts.google.com", "www.gstatic.com", "www.googleapis.com", "www.youtube.com",
                    "www.msftconnecttest.com", "example.org", "notgoogle.com", TestIp })
                {
                    using var ct = CancellationTokenSource.CreateLinkedTokenSource(token);
                    ct.CancelAfter(4000);
                    await ClientAsync(port, host, ct.Token);
                    string output = await sink.Reader.ReadAsync(ct.Token);
                    Console.WriteLine($"ROUTELAB {mode} {host} -> {output}");
                    // Google and YouTube share google.com in the Preview 2 rule set.
                    bool routed = mode != "other-app" && (host.EndsWith(".google.com", StringComparison.Ordinal)
                        || host == "www.youtube.com"
                        || (mode != "google-off" && (host is "www.gstatic.com" or "www.googleapis.com")));
                    string destination = mode == "compare-override" ? host : TestIp;
                    var expected = (routed ? "FLY-JP " : "UNMATCHED ") + destination + ":443";
                    if (output != expected) throw new InvalidOperationException($"Expected {expected} for {mode} {host}");
                }
            }
            finally
            {
                if (!child.HasExited) child.Kill();
                await child.WaitForExitAsync();
            }
        }
        finally
        {
            deadline.Cancel();
            await Task.WhenAll(a, b);
            await TestDirectory.CleanupAsync(folder.FullName);
        }
    }
}
