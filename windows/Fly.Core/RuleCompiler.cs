using System.Globalization;
using System.Net;
using System.Text;

namespace Fly.Core;

/// <summary>Build only the selective Windows TUN profile; never set a system proxy.</summary>
public static class RuleCompiler
{
    private static readonly string[] Browsers =
    [
        "msedge.exe", "chrome.exe", "firefox.exe", "brave.exe", "opera.exe", "opera_gx.exe",
        "vivaldi.exe", "arc.exe", "chromium.exe", "librewolf.exe", "waterfox.exe", "floorp.exe"
    ];

    internal static string Domain(string value)
    {
        var host = value.Trim().TrimEnd('.');
        if (host.StartsWith("*.", StringComparison.Ordinal)) host = host[2..];
        try { host = new IdnMapping { UseStd3AsciiRules = true }.GetAscii(host).ToLowerInvariant(); }
        catch (ArgumentException) { throw new ArgumentException("请使用有效的公网域名。"); }
        var labels = host.Split('.');
        if (host.Length > 253 || labels.Length < 2 || IPAddress.TryParse(host, out _) ||
            labels.Any(l => l.Length is < 1 or > 63 || l[0] == '-' || l[^1] == '-' ||
                            l.Any(c => !char.IsAsciiLetterOrDigit(c) && c != '-')) ||
            labels[^1].All(char.IsAsciiDigit) || labels[^1] is "localhost" or "local" or "lan" ||
            host == "home.arpa" || host.EndsWith(".home.arpa", StringComparison.Ordinal))
            throw new ArgumentException("请使用有效的公网域名。");
        return host;
    }

    internal static string ProcessName(string name)
    {
        if (name.Length is < 5 or > 255 || !name.EndsWith(".exe", StringComparison.OrdinalIgnoreCase) ||
            name != name.Trim() || name.Any(c => char.IsControl(c) || "\\/,\"()#<>:|?*\u2028\u2029".Contains(c)) ||
            Browsers.Contains(name, StringComparer.OrdinalIgnoreCase))
            throw new ArgumentException("请检查应用的 EXE 文件名，浏览器只能按网站分流。");
        return name;
    }

    public static async Task<string> BuildAsync(SessionRequest request, string home, string secret, CancellationToken token)
    {
        token.ThrowIfCancellationRequested();
        if (request.Options.Port is < 1024 or > 65535 || string.IsNullOrWhiteSpace(secret) ||
            secret.Any(c => char.IsControl(c) || c is '\u2028' or '\u2029'))
            throw new ArgumentException("控制器配置无效。");

        var processes = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        var domains = new HashSet<string>(StringComparer.Ordinal);
        foreach (var rule in request.Rules)
        {
            if (rule.Id == "dmm_full" || (rule.IsApp ? rule.Processes : rule.Domains).Length == 0)
                throw new ArgumentException("选择中含有不支持的规则，请刷新后重试。");
            if (rule.Id == "spotify")
            {
                // The desktop rule must never include a user-picked browser or launcher.
                processes.Add("Spotify.exe");
            }
            else if (rule.IsApp)
            {
                foreach (var name in rule.Processes) processes.Add(ProcessName(name));
                if (request.Options.GameExes.TryGetValue(rule.Id, out string? extra) && !string.IsNullOrWhiteSpace(extra))
                    processes.Add(ProcessName(Path.GetFileName(extra.Replace('\\', '/'))));
            }
            else
                foreach (var name in rule.Domains) domains.Add(Domain(name));
        }
        if (processes.Count + domains.Count == 0) throw new ArgumentException("请先勾选应用或网站。");

        var providers = await NodeSources.PrepareAsync(request, home, token).ConfigureAwait(false);
        var yaml = new StringBuilder();
        void Line(string text) => yaml.Append(text).Append('\n');
        static string Q(string value) => "'" + value.Replace("'", "''") + "'";
        Line($"""
            allow-lan: false
            bind-address: 127.0.0.1
            mode: rule
            log-level: warning
            ipv6: true
            unified-delay: true
            tcp-concurrent: true
            keep-alive-interval: 30
            external-controller: 127.0.0.1:{request.Options.Port}
            secret: {Q(secret)}
            find-process-mode: always
            profile:
              store-selected: false
              store-fake-ip: false
            dns:
              enable: false
            tun:
              enable: true
              stack: system
              auto-route: true
              auto-detect-interface: true
              strict-route: false
              dns-mode: disabled
              dns-hijack: []
            """);
        if (domains.Count > 0)
            Line("""
                sniffer:
                  enable: true
                  parse-pure-ip: true
                  override-destination: false
                  sniff:
                    TLS: {ports: [443, 8443], override-destination: false}
                    HTTP: {ports: [80, 8080], override-destination: false}
                    QUIC: {ports: [443, 8443], override-destination: false}
                """);
        Line("proxy-providers:");
        foreach (var provider in providers)
        {
            Line($"  {provider.Name}:");
            if (provider.Url is null)
                Line("    type: file");
            else
            {
                Line("    type: http");
                Line($"    url: {Q(provider.Url)}");
                Line("    interval: 3600");
                Line("    override:");
                Line($"      additional-prefix: '[S{provider.Number}] '");
            }
            Line($"    path: ./provider/{provider.FileName}");
            Line("""
                    exclude-type: 'direct|reject|pass'
                    health-check:
                      enable: true
                      url: https://www.gstatic.com/generate_204
                      interval: 300
                      timeout: 5000
                      lazy: true
                """);
        }
        // A provider may contain a misleadingly named DIRECT node. The group
        // begins on REJECT until the controller has verified an actual exit.
        Line("""
            proxy-groups:
              - name: FLY-JP
                type: select
                proxies:
                  - REJECT
                use:
            """);
        foreach (var provider in providers) Line($"      - {provider.Name}");
        Line("""
            rules:
              - DST-PORT,53,DIRECT
              - DST-PORT,853,DIRECT
              - IP-CIDR,127.0.0.0/8,DIRECT,no-resolve
              - IP-CIDR,10.0.0.0/8,DIRECT,no-resolve
              - IP-CIDR,172.16.0.0/12,DIRECT,no-resolve
              - IP-CIDR,192.168.0.0/16,DIRECT,no-resolve
              - IP-CIDR,169.254.0.0/16,DIRECT,no-resolve
              - IP-CIDR6,::1/128,DIRECT,no-resolve
              - IP-CIDR6,fc00::/7,DIRECT,no-resolve
              - IP-CIDR6,fe80::/10,DIRECT,no-resolve
              - DOMAIN-SUFFIX,local,DIRECT
              - DOMAIN-SUFFIX,home.arpa,DIRECT
              - IP-CIDR,100.64.0.0/10,DIRECT,no-resolve
            """);
        if (processes.Contains("Spotify.exe"))
            Line("  - AND,((NETWORK,udp),(DST-PORT,443),(PROCESS-NAME,Spotify.exe)),REJECT");
        foreach (var process in processes) Line($"  - PROCESS-NAME,{process},FLY-JP");
        foreach (var host in domains)
            foreach (var browser in Browsers)
                Line($"  - AND,((PROCESS-NAME,{browser}),(DOMAIN-SUFFIX,{host})),FLY-JP");
        Line("  - MATCH,DIRECT");
        token.ThrowIfCancellationRequested();
        return yaml.ToString().ReplaceLineEndings("\n");
    }
}
