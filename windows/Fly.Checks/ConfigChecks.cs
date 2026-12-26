using System.Diagnostics;
using System.Net;
using System.Net.Sockets;
using System.Text;
using System.Text.Json.Nodes;

namespace Fly.Core;

public static class ConfigChecks
{
    private static void Check(bool passed, string reason)
    {
        if (!passed) throw new InvalidOperationException(reason);
    }

    private static async Task RejectAsync<T>(Func<Task> action) where T : Exception
    {
        try { await action(); }
        catch (T) { return; }
        throw new InvalidOperationException($"Expected {typeof(T).Name}");
    }

    public static async Task RunAsync()
    {
        var root = Directory.CreateTempSubdirectory("FlyConfig-");
        try
        {
            var config = new Configuration(root.FullName, Path.Combine(AppContext.BaseDirectory, "rules"));
            var rules = config.LoadRules();
            var defaults = config.Load();
            var ids = rules.Select(r => r.Id).ToArray();
            Check(rules.Count(r => r.IsApp) >= 4 && rules.Count(r => !r.IsApp) >= 8 && !ids.Contains("dmm_full"),
                "Missing defaults or legacy browser rule exposed");
            Check(Configuration.Selected(defaults, rules).SequenceEqual(ids), "New install must enable all rules");

            string settings = Path.Combine(root.FullName, "private", "app_settings.json");
            string source = Path.Combine(root.FullName, "private", "node_source.json");
            string sites = Path.Combine(root.FullName, "private", "custom_profiles.json");
            string nodes = Path.Combine(root.FullName, "private", "nodes.yaml");
            string home = Path.Combine(root.FullName, "runtime");
            File.WriteAllText(settings, """
                {"controller_port":19201,"nikke_exe":"C:\\Games\\launcher.exe","api_secret":"legacy",
                 "selective_profiles":["dmm"],"extension":{"value":23}}
                """);
            File.WriteAllText(source, """
                {"mode":"subscription","subscription_url":"https://example.invalid/s1",
                 "subscription_urls":["https://example.invalid/s2","https://example.invalid/s2"],"future":true}
                """);
            var legacy = config.Load();
            Check(Configuration.Selected(legacy, rules).SequenceEqual(["dmm"]), "Preview selection migration");
            Check(legacy.Port == 19201 && legacy.GameExes.ContainsKey("nikke") && legacy.SubscriptionMode &&
                legacy.SubscriptionUrls.SequenceEqual(["https://example.invalid/s1", "https://example.invalid/s2"]),
                "Legacy settings migration");
            config.Save(legacy with { KnownIds = ids, SelectedIds = ["spotify"], SubscriptionMode = false });
            var saved = config.Load();
            var original = JsonNode.Parse(File.ReadAllText(settings))!;
            Check(original["api_secret"]!.ToString() == "legacy" && original["extension"]!["value"]!.GetValue<int>() == 23 &&
                JsonNode.Parse(File.ReadAllText(source))!["future"]!.GetValue<bool>() && !saved.SubscriptionMode,
                "Settings roundtrip discarded other fields");

            config.AddWebsite("https://www.bücher.example:8443/p?private=query", "Books");
            var custom = config.LoadRules().Single(r => r.Custom);
            Check(custom.Domains.Single() == "xn--bcher-kva.example" &&
                custom.ProbeUrls.Single() == "https://www.xn--bcher-kva.example:8443/" &&
                !File.ReadAllText(sites).Contains("query"), "Custom domain conversion or query persisted");
            Check(Configuration.Selected(saved, config.LoadRules()).ToHashSet().SetEquals(["spotify", custom.Id]),
                "Manual opt-outs or new default");
            foreach (string bad in new[] { "127.0.0.1", "x.local", "home.arpa", "https://a:b@example.org", "bücher.example" })
                await RejectAsync<ArgumentException>(() => { config.AddWebsite(bad, ""); return Task.CompletedTask; });
            config.RemoveWebsite(custom.Id);
            config.AddWebsite("www.github.io", "");
            Check(config.LoadRules().Single(r => r.Custom).Domains.Single() == "www.github.io", "Tenant widened");
            config.RemoveWebsite(config.LoadRules().Single(r => r.Custom).Id);
            Check(config.LoadRules().Length == rules.Length, "Custom deletion");

            var request = new SessionRequest(root.FullName, rules, saved);
            Task<string> Build(SessionRequest r, CancellationToken ct = default) =>
                RuleCompiler.BuildAsync(r, home, "local-test", ct);
            await RejectAsync<InvalidDataException>(() => Build(request)); // Empty template.
            await RejectAsync<OperationCanceledException>(() => Build(request, new CancellationToken(true)));
            await RejectAsync<ArgumentException>(() => Build(request with { Rules = [] }));
            const string body = "proxies:\n  - {name: Japan01, type: http, server: 127.0.0.1, port: 12345}\n";
            File.WriteAllText(nodes, body.Replace("\n", "\r\n"), Encoding.Unicode);
            var yaml = await Build(request);
            string provider = Path.Combine(home, "provider", "nodes.yaml");
            Check(File.ReadAllBytes(provider).SequenceEqual(Encoding.UTF8.GetBytes(body)), "BOM and line endings");
            Check(yaml.Contains("dns:\n  enable: false") && yaml.Contains("dns-mode: disabled") &&
                yaml.Contains("dns-hijack: []") && yaml.Contains("strict-route: false") &&
                yaml.Contains("proxies:\n      - REJECT") && yaml.Contains("exclude-type: 'direct|reject|pass'") &&
                yaml.Contains("PROCESS-NAME,launcher.exe,FLY-JP") && !yaml.Contains("mixed-port:") &&
                yaml.EndsWith("  - MATCH,DIRECT\n", StringComparison.Ordinal), "Selective TUN defaults");
            Check(!yaml.Contains("example.invalid") && !yaml.Contains("legacy"), "Unexpected client settings in YAML");
            await VerifyWithMihomoAsync(home, yaml);

            var spotify = rules.Single(r => r.Id == "spotify");
            var dmm = rules.Single(r => r.Id == "dmm");
            saved.GameExes["spotify"] = @"C:\Apps\chrome.exe";
            var app = await Build(request with { Rules = [spotify] });
            Check(app.Contains("PROCESS-NAME,Spotify.exe,FLY-JP") && app.Contains("(DST-PORT,443),(PROCESS-NAME,Spotify.exe)),REJECT") &&
                !app.Contains("chrome.exe") && !app.Contains("spotify.com") && !app.Contains("sniffer:"),
                "Spotify EXE isolation");
            var web = await Build(request with { Rules = [dmm] });
            Check(web.Contains("AND,((PROCESS-NAME,chrome.exe),(DOMAIN-SUFFIX,dmm.com)),FLY-JP") &&
                web.Contains("override-destination: false") && !web.Contains("PROCESS-NAME,chrome.exe,FLY-JP") &&
                !web.Contains("Spotify.exe") && !web.Contains("google.com"), "Browser and domain must both match");
            var nikke = rules.Single(r => r.Id == "nikke");
            foreach (var name in new[] { "a.exe,REJECT.exe", "a\nb.exe", "*.exe", "chrome.exe" })
                await RejectAsync<ArgumentException>(() => Build(request with { Rules = [nikke with { Processes = [name] }] }));
            foreach (var name in new[] { "a,REJECT", "x.home.arpa", "test.lan", "a..com", "127.0.0.1" })
                await RejectAsync<ArgumentException>(() => Build(request with { Rules = [dmm with { Domains = [name] }] }));

            await VerifySubscriptionsAsync(request, home, body);
            if (!OperatingSystem.IsWindows())
            {
                File.Delete(provider);
                File.CreateSymbolicLink(provider, nodes);
                await RejectAsync<InvalidDataException>(() => Build(request));
                Check(File.ReadAllText(nodes).Contains("\r\n"), "Source was overwritten via link");
            }
            File.WriteAllText(settings, "{bad");
            await RejectAsync<InvalidDataException>(() => { config.Save(saved); return Task.CompletedTask; });
            Check(File.ReadAllText(settings) == "{bad", "Damaged JSON must not be replaced");
        }
        finally { root.Delete(true); }
    }

    private static async Task VerifySubscriptionsAsync(SessionRequest request, string home, string body)
    {
        using var listener = new TcpListener(IPAddress.Loopback, 0);
        listener.Start();
        var url = $"http://127.0.0.1:{((IPEndPoint)listener.LocalEndpoint).Port}/test'a";
        using var deadline = new CancellationTokenSource(TimeSpan.FromSeconds(10));
        var ct = deadline.Token;
        async Task RespondAsync()
        {
            using var socket = await listener.AcceptTcpClientAsync(ct);
            using var stream = socket.GetStream();
            using var reader = new StreamReader(stream);
            while (await reader.ReadLineAsync(ct) is { Length: > 0 }) { }
            string response = "HTTP/1.1 200 OK\r\nConnection: close\r\n" +
                "Subscription-Userinfo: upload=1; download=5.0; total=100; expire=1900000000000\r\n" +
                $"Content-Length: {Encoding.UTF8.GetByteCount(body)}\r\n\r\n{body}";
            await stream.WriteAsync(Encoding.UTF8.GetBytes(response), ct);
        }

        var reply = RespondAsync();
        var quotas = await NodeSources.QuotasAsync(["invalid", url], ct);
        await reply;
        Check(quotas.SequenceEqual([new Quota(2, 1, 5, 100, 1900000000)]), "Quota parsing and ordering");
        var sub = request with { Options = request.Options with { SubscriptionMode = true, SubscriptionUrls = [url, url] } };
        reply = RespondAsync();
        var yaml = await RuleCompiler.BuildAsync(sub, home, "local-test", ct);
        await reply;
        listener.Stop();
        Check(yaml.Contains("[S1] ") && !yaml.Contains("[S2] ") && yaml.Contains("/test''a'"), "Subscription dedupe and escaping");
        var path = yaml.Split('\n').Single(l => l.StartsWith("    path: ./provider/", StringComparison.Ordinal));
        File.WriteAllText(Path.Combine(home, "provider", path.Split('/')[^1]), body);
        Check(yaml == await RuleCompiler.BuildAsync(sub, home, "local-test", ct), "Offline cache fallback");
        await VerifyWithMihomoAsync(home, yaml);
    }

    // Optional syntax check using the same trusted core as the Python suite.
    // -t parses the profile without bringing up a TUN interface.
    private static async Task VerifyWithMihomoAsync(string home, string yaml)
    {
        var core = Environment.GetEnvironmentVariable("FLY_TEST_MIHOMO");
        if (string.IsNullOrWhiteSpace(core)) return;
        string file = Path.Combine(home, "config.yaml");
        File.WriteAllText(file, yaml);
        var start = new ProcessStartInfo(core) { UseShellExecute = false, ArgumentList = { "-d", home, "-f", file, "-t" } };
        using var process = Process.Start(start)!;
        using var deadline = new CancellationTokenSource(TimeSpan.FromSeconds(15));
        try { await process.WaitForExitAsync(deadline.Token); }
        finally { if (!process.HasExited) process.Kill(); }
        Check(process.ExitCode == 0, "Mihomo rejected the generated profile");
    }
}
