using System.Globalization;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using System.Text.RegularExpressions;

namespace Fly.Core;

/// <summary>Read and update v0.11 private files without replacing fields owned by other clients.</summary>
public sealed class Configuration(string dataRoot, string rulesDir)
{
    private const string DefaultProbe = "https://www.gstatic.com/generate_204";
    private static readonly string[] DefaultKeywords =
        ["Japan", "JPN", "JP", "日本", "Tokyo", "Osaka", "東京", "东京", "大阪", "🇯🇵"];
    private static readonly string[] SharedDomains =
    [
        "github.io", "pages.dev", "blogspot.com", "appspot.com", "workers.dev",
        "vercel.app", "netlify.app", "web.app", "firebaseapp.com", "herokuapp.com",
        "azurewebsites.net", "onrender.com", "railway.app", "surge.sh", "amazonaws.com",
        "cloudfront.net", "notion.site", "githubusercontent.com", "storage.googleapis.com", "azureedge.net"
    ];

    private readonly object gate = new();
    private readonly string folder = Path.Combine(dataRoot, "private");
    private string SettingsPath => Path.Combine(folder, "app_settings.json");
    private string SourcesPath => Path.Combine(folder, "node_source.json");
    private string SitesPath => Path.Combine(folder, "custom_profiles.json");

    private static JsonObject Read(string path)
    {
        try
        {
            return JsonNode.Parse(File.ReadAllText(path)) as JsonObject ?? throw new JsonException();
        }
        catch (FileNotFoundException) { return new(); }
        catch (DirectoryNotFoundException) { return new(); }
        catch (JsonException)
        {
            // Avoid including any JSON fragments (possibly subscription credentials) in diagnostics.
            throw new InvalidDataException($"{Path.GetFileName(path)} 格式错误，请修正后再试。");
        }
    }

    private static readonly JsonSerializerOptions JsonFormat = new() { WriteIndented = true };
    private static void Write(string path, JsonObject data)
    {
        var tmp = $"{path}.{Guid.NewGuid():N}.tmp";
        try
        {
            using (var stream = new FileStream(tmp, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            {
                JsonSerializer.Serialize(stream, data, JsonFormat);
                stream.Flush(true);
            }
            File.Move(tmp, path, overwrite: true);
        }
        finally { File.Delete(tmp); }
    }

    private static string Text(JsonNode? value) =>
        value is JsonValue v && v.TryGetValue<string>(out var text) ? text.Trim() : "";

    private static string[] Strings(JsonNode? value) =>
        (value is JsonArray a ? a.Select(Text) : new[] { Text(value) })
        .Where(x => x.Length != 0).Distinct(StringComparer.Ordinal).ToArray();

    private static int Number(JsonNode? value, int fallback, int min, int max) =>
        int.TryParse(value?.ToString(), NumberStyles.Integer, CultureInfo.InvariantCulture, out var n)
            ? Math.Clamp(n, min, max) : fallback;

    private static bool Flag(JsonNode? value, bool fallback = false) =>
        value?.ToString().Trim().ToLowerInvariant() switch
        {
            "1" or "true" or "yes" or "on" => true,
            "0" or "false" or "no" or "off" or "" => false,
            _ => fallback
        };

    private static bool ValidId(string id) => Regex.IsMatch(id, @"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}\z");

    public Options Load()
    {
        lock (gate)
        {
            Directory.CreateDirectory(folder);
            var nodes = Path.Combine(folder, "nodes.yaml");
            if (!File.Exists(nodes))
            {
                using var output = new FileStream(nodes, FileMode.CreateNew, FileAccess.Write, FileShare.None);
                output.Write("proxies:\n  # Add Clash/Mihomo proxies here.\n"u8);
            }
            var settings = Read(SettingsPath);
            var sources = Read(SourcesPath);
            var urls = Strings(sources["subscription_urls"]).Where(NodeSources.IsUrl).ToList();
            var legacy = Text(sources["subscription_url"]);
            if (NodeSources.IsUrl(legacy) && !urls.Contains(legacy)) urls.Insert(0, legacy);
            var keywords = Strings(settings["jp_keywords"]).Where(s => s.Length >= 2)
                .Distinct(StringComparer.OrdinalIgnoreCase).ToArray();
            var exes = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
            if (settings["game_exes"] is JsonObject paths)
                foreach (var (id, path) in paths)
                    if (Text(path) is { Length: > 0 } name) exes[id] = name;
            if (Text(settings["nikke_exe"]) is { Length: > 0 } old) exes.TryAdd("nikke", old);
            var probe = Text(settings["latency_test_url"]);
            var port = Number(settings["controller_port"], 19090, 1024, 65535);
            if (port == Number(settings["mixed_port"], 17890, 1024, 65535))
                port = port == 19090 ? 19091 : 19090;
            return new Options(port, Number(settings["latency_timeout_ms"], 5000, 1000, 30000),
                NodeSources.IsUrl(probe) ? probe : DefaultProbe,
                keywords.Length == 0 ? [.. DefaultKeywords] : keywords,
                exes, Flag(settings["close_to_tray"], true),
                Strings(settings["selective_profiles"]).Where(ValidId).ToArray(),
                Strings(settings["selective_known_profiles"]).Where(ValidId).ToArray(),
                Text(sources["mode"]).Equals("subscription", StringComparison.OrdinalIgnoreCase),
                urls.ToArray());
        }
    }

    public void Save(Options options)
    {
        var urls = options.SubscriptionUrls.Select(x => x.Trim()).Where(x => x.Length != 0)
            .Distinct(StringComparer.Ordinal).ToArray();
        if (urls.Any(url => !NodeSources.IsUrl(url)))
            throw new ArgumentException("每行请输入一个完整的 HTTP 或 HTTPS 订阅链接。");
        if (options.Port is < 1024 or > 65535 || options.TimeoutMs is < 1000 or > 30000)
            throw new ArgumentException("请检查控制端口和测速超时时间。");
        if (!NodeSources.IsUrl(options.ProbeUrl))
            throw new ArgumentException("请检查测速网址。");
        lock (gate)
        {
            Directory.CreateDirectory(folder);
            var settings = Read(SettingsPath);
            var sources = Read(SourcesPath);
            settings["controller_port"] = options.Port;
            settings["latency_timeout_ms"] = options.TimeoutMs;
            settings["latency_test_url"] = options.ProbeUrl;
            settings["jp_keywords"] = JsonSerializer.SerializeToNode(options.Keywords);
            settings["game_exes"] = JsonSerializer.SerializeToNode(options.GameExes);
            settings.Remove("nikke_exe"); // Already migrated on Load.
            settings["close_to_tray"] = options.CloseToTray;
            settings["selective_profiles"] = JsonSerializer.SerializeToNode(options.SelectedIds.Distinct());
            settings["selective_known_profiles"] = JsonSerializer.SerializeToNode(options.KnownIds.Distinct());
            sources["mode"] = options.SubscriptionMode ? "subscription" : "file";
            sources["subscription_url"] = urls.FirstOrDefault() ?? "";
            sources["subscription_urls"] = JsonSerializer.SerializeToNode(urls);
            Write(SettingsPath, settings);
            Write(SourcesPath, sources);
        }
    }

    public static string[] Selected(Options options, Rule[] rules)
    {
        var selected = options.SelectedIds.ToHashSet();
        var known = options.KnownIds.ToHashSet();
        // Legacy previews stored only selected IDs. Later snapshots also remember
        // explicit opt-outs, so genuinely new rules can default to enabled.
        bool legacy = known.Count == 0 && selected.Count > 0;
        return rules.Select(r => r.Id).Where(id => selected.Contains(id) || (!legacy && !known.Contains(id))).ToArray();
    }

    public Rule[] LoadRules()
    {
        lock (gate)
        {
            var rules = new Dictionary<string, (Rule Item, int Order)>(StringComparer.OrdinalIgnoreCase);
            void Add(JsonObject json, bool custom)
            {
                string id = Text(json["id"]);
                if (!ValidId(id) || id == "dmm_full" || Flag(json["full_browser"]) || rules.ContainsKey(id)) return;
                var processes = Strings(json["processes"]);
                bool app = processes.Length > 0 || Text(json["launch_mode"]).Equals("tun", StringComparison.OrdinalIgnoreCase);
                string[] domains;
                try
                {
                    domains = app ? [] : Strings(json["domains"]).Select(RuleCompiler.Domain).Distinct().ToArray();
                    if (app) processes = processes.Select(RuleCompiler.ProcessName).Distinct(StringComparer.OrdinalIgnoreCase).ToArray();
                }
                catch (ArgumentException) when (custom) { return; } // Unusable legacy rules remain on disk.
                if (app ? processes.Length == 0 : domains.Length == 0) return;
                var name = Text(json["name"]);
                var probes = Strings(json["latency_test_urls"]).Where(NodeSources.IsUrl).ToArray();
                var oldProbe = Text(json["latency_test_url"]);
                if (probes.Length == 0 && NodeSources.IsUrl(oldProbe)) probes = [oldProbe];
                rules.Add(id, (new Rule(id, name.Length == 0 ? id : name, app, processes, domains, probes, custom),
                    Number(json["sort"], 99, -100000, 100000)));
            }

            foreach (var file in Directory.EnumerateFiles(rulesDir, "*.json").Order()) Add(Read(file), false);
            foreach (var item in Sites(Read(SitesPath)).OfType<JsonObject>()) Add(item, true);
            return rules.Values.OrderByDescending(r => r.Item.IsApp).ThenBy(r => r.Item.Custom)
                .ThenBy(r => r.Order).ThenBy(r => r.Item.Id, StringComparer.Ordinal).Select(r => r.Item).ToArray();
        }
    }

    private static JsonArray Sites(JsonObject root)
    {
        root["profiles"] ??= new JsonArray();
        return root["profiles"] as JsonArray ?? throw new InvalidDataException("自定义网站列表格式错误。");
    }

    public void AddWebsite(string hostname, string displayName)
    {
        var input = hostname.Trim();
        if (!input.Contains("://", StringComparison.Ordinal)) input = "https://" + input;
        if (!NodeSources.IsUrl(input)) throw new ArgumentException("请输入有效的网站域名或 HTTP(S) 网址。");
        var uri = new Uri(input);
        if (uri.UserInfo.Length != 0) throw new ArgumentException("网站地址不能包含账号或密码。");
        var host = RuleCompiler.Domain(uri.IdnHost);
        var domain = host.StartsWith("www.", StringComparison.Ordinal) && host.Count(c => c == '.') >= 2 &&
                     !SharedDomains.Any(s => host.EndsWith("." + s, StringComparison.Ordinal)) ? host[4..] : host;
        // Never save paths, query strings or fragments supplied in a pasted URL.
        string probe = $"{uri.Scheme}://{host}" + (uri.IsDefaultPort ? "" : $":{uri.Port}") + "/";
        string slug = Regex.Replace(domain, "[^a-z0-9]+", "-").Trim('-');
        if (slug.Length > 48)
            slug = slug[..35].TrimEnd('-') + "-" + Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(domain)))[..12];
        var name = Regex.Replace(displayName, @"[\r\n\t]+", " ").Trim();
        if (name.Length > 120) throw new ArgumentException("网站名称最多可以输入 120 个字符。");
        lock (gate)
        {
            var rules = LoadRules();
            if (rules.Any(r => r.Custom && r.Domains.Contains(domain)))
                throw new ArgumentException("此网站已添加。");
            var root = Read(SitesPath);
            var sites = Sites(root);
            var ids = rules.Select(r => r.Id).Concat(sites.OfType<JsonObject>().Select(r => Text(r["id"])))
                .ToHashSet(StringComparer.OrdinalIgnoreCase);
            string id = slug;
            for (int i = 2; ids.Contains(id); i++) id = $"{slug}-{i}";
            sites.Add(new JsonObject
            {
                ["id"] = id, ["name"] = name.Length == 0 ? domain : name,
                ["category"] = "Custom", ["launch_mode"] = "browser", ["url"] = probe,
                ["domains"] = new JsonArray(domain), ["latency_test_urls"] = new JsonArray(probe)
            });
            Directory.CreateDirectory(folder);
            Write(SitesPath, root);
        }
    }

    public void RemoveWebsite(string id)
    {
        lock (gate)
        {
            var root = Read(SitesPath);
            var sites = Sites(root);
            var item = sites.OfType<JsonObject>().FirstOrDefault(r => Text(r["id"]) == id);
            if (item is null) throw new ArgumentException("未找到该自定义网站。");
            sites.Remove(item);
            Write(SitesPath, root);
        }
    }
}
