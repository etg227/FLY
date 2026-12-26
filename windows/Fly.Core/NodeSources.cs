using System.Globalization;
using System.Net;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;

namespace Fly.Core;

public sealed record Quota(int Source, long Upload, long Download, long Total, long Expire);

public static class NodeSources
{
    internal sealed record Provider(string Name, int Number, string FileName, string? Url = null);

    private static readonly HttpClient Client = new(new SocketsHttpHandler
    {
        UseProxy = false,
        UseCookies = false,
        AutomaticDecompression = DecompressionMethods.All,
        PooledConnectionLifetime = TimeSpan.FromMinutes(2)
    }) { Timeout = Timeout.InfiniteTimeSpan };

    internal static bool IsUrl(string value) =>
        !value.Any(c => char.IsControl(c) || char.IsWhiteSpace(c) || c == '\\') &&
        Uri.TryCreate(value, UriKind.Absolute, out var uri) && uri.Scheme is "https" or "http" && uri.Host.Length > 0;

    private static void CheckPath(string path)
    {
        try
        {
            if (File.GetAttributes(path).HasFlag(FileAttributes.ReparsePoint))
                throw new InvalidDataException("节点目录或文件不能使用符号链接或联接点。");
        }
        catch (FileNotFoundException) { }
        catch (DirectoryNotFoundException) { }
    }

    internal static async Task<Provider[]> PrepareAsync(SessionRequest request, string home, CancellationToken token)
    {
        token.ThrowIfCancellationRequested();
        string folder = Path.Combine(home, "provider");
        CheckPath(home);
        CheckPath(folder);
        Directory.CreateDirectory(folder);
        if (!request.Options.SubscriptionMode)
        {
            var source = Path.Combine(request.DataRoot, "private", "nodes.yaml");
            CheckPath(Path.GetDirectoryName(source)!);
            CheckPath(source);
            if (!File.Exists(source)) throw new InvalidDataException("请先在 private/nodes.yaml 中添加节点。");
            string body = (await File.ReadAllTextAsync(source, token).ConfigureAwait(false)).ReplaceLineEndings("\n");
            if (!Regex.IsMatch(body, """(?m)^\s*["']?proxies["']?\s*:""") ||
                !Regex.IsMatch(body, """(?m)(?:^\s*-\s*|[{,]\s*|^\s+)["']?name["']?\s*:"""))
                throw new InvalidDataException("请在 private/nodes.yaml 的 proxies 列表中添加有效的节点。");

            // Only load this file as provider data. Never splice its YAML into
            // the privileged core configuration, even if it has its own rules.
            string copy = Path.Combine(folder, "nodes.yaml");
            CheckPath(copy);
            string tmp = $"{copy}.{Guid.NewGuid():N}.tmp";
            try
            {
                await using (var output = new FileStream(tmp, FileMode.CreateNew, FileAccess.Write, FileShare.None,
                    8192, FileOptions.Asynchronous))
                    await output.WriteAsync(Encoding.UTF8.GetBytes(body), token).ConfigureAwait(false);
                token.ThrowIfCancellationRequested();
                File.Move(tmp, copy, overwrite: true);
            }
            finally { File.Delete(tmp); }
            return [new("USER", 0, "nodes.yaml")];
        }

        string[] urls = request.Options.SubscriptionUrls.Select(s => s.Trim()).Where(s => s.Length != 0).Distinct().ToArray();
        if (urls.Length == 0 || urls.Any(u => !IsUrl(u)))
            throw new InvalidDataException("请先在设置中添加有效的订阅链接。");

        return await PrepareSubscriptionsAsync(folder, urls, token).ConfigureAwait(false);
    }

    private static async Task<Provider[]> PrepareSubscriptionsAsync(string folder, string[] urls, CancellationToken token)
    {
        var entries = new Provider?[urls.Length];
        await Parallel.ForEachAsync(Enumerable.Range(0, urls.Length), ParallelOptionsFor(token), async (i, ct) =>
        {
            var url = urls[i];
            var id = Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(url)))[..24];
            var fileName = $"sub_{id}.yaml";
            var cache = Path.Combine(folder, fileName);
            CheckPath(cache);
            // A cached HTTP provider can initialize offline. Mihomo refreshes
            // these on its own schedule, so avoid an additional startup GET.
            if (File.Exists(cache))
            {
                await using var input = File.OpenRead(cache);
                if (await LooksLikeSubscriptionAsync(input, ct).ConfigureAwait(false))
                {
                    entries[i] = new($"USER{i + 1}", i + 1, fileName, url);
                    return;
                }
            }
            var probe = await ProbeAsync(url, i + 1, true, ct).ConfigureAwait(false);
            if (probe.Usable) entries[i] = new($"USER{i + 1}", i + 1, fileName, url);
        }).ConfigureAwait(false);
        var providers = entries.OfType<Provider>().ToArray();
        if (providers.Length == 0) throw new InvalidDataException("未找到可用的订阅或本地缓存，请检查链接和网络。");
        return providers;
    }

    private static ParallelOptions ParallelOptionsFor(CancellationToken token) =>
        new() { MaxDegreeOfParallelism = 4, CancellationToken = token };

    public static async Task<Quota[]> QuotasAsync(string[] urls, CancellationToken token)
    {
        var results = new Quota?[urls.Length];
        await Parallel.ForEachAsync(Enumerable.Range(0, urls.Length), ParallelOptionsFor(token), async (i, ct) =>
        {
            if (IsUrl(urls[i]))
                results[i] = (await ProbeAsync(urls[i], i + 1, false, ct).ConfigureAwait(false)).Quota;
        }).ConfigureAwait(false);
        return results.OfType<Quota>().ToArray();
    }

    private static async Task<(bool Usable, Quota? Quota)> ProbeAsync(string url, int source,
        bool checkBody, CancellationToken token)
    {
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(token);
        timeout.CancelAfter(TimeSpan.FromSeconds(8));
        try
        {
            using var request = new HttpRequestMessage(HttpMethod.Get, url);
            request.Headers.TryAddWithoutValidation("User-Agent", "clash.meta; mihomo (FLY)");
            using var response = await Client.SendAsync(request, HttpCompletionOption.ResponseHeadersRead, timeout.Token)
                .ConfigureAwait(false);
            if (!response.IsSuccessStatusCode) return default;
            var quota = response.Headers.TryGetValues("subscription-userinfo", out var headers)
                ? ParseQuota(source, string.Join(';', headers)) : null;
            if (!checkBody) return (true, quota);
            await using var stream = await response.Content.ReadAsStreamAsync(timeout.Token).ConfigureAwait(false);
            return (await LooksLikeSubscriptionAsync(stream, timeout.Token).ConfigureAwait(false), quota);
        }
        catch (OperationCanceledException) when (!token.IsCancellationRequested) { return default; }
        catch (Exception e) when (e is HttpRequestException or IOException or InvalidDataException or UriFormatException)
        {
            // Never send network exception text to the UI or logs. It may include the URL.
            token.ThrowIfCancellationRequested();
            return default;
        }
    }

    private static async Task<bool> LooksLikeSubscriptionAsync(Stream stream, CancellationToken token)
    {
        byte[] buffer = new byte[65536];
        int count = await stream.ReadAtLeastAsync(buffer, buffer.Length, throwOnEndOfStream: false, token)
            .ConfigureAwait(false);
        var text = Encoding.UTF8.GetString(buffer, 0, count).TrimStart('\uFEFF').Trim();
        if (text.Length == 0 || text[0] == '<') return false;
        static bool HasLinks(string data) =>
            Regex.IsMatch(data, @"(?im)^\s*(?:ssr?|vmess|vless|trojan|hysteria2?|hy2|tuic|wireguard)://");
        if (Regex.IsMatch(text, """(?m)^\s*["']?proxies["']?\s*:""") || HasLinks(text)) return true;
        var compact = string.Concat(text.Where(c => !char.IsWhiteSpace(c))).Replace('-', '+').Replace('_', '/');
        if (compact.Length < 24) return false;
        // Only the beginning may have been read, so decode complete groups.
        if (!Convert.TryFromBase64Chars(compact.AsSpan(0, compact.Length / 4 * 4), buffer, out int decoded))
            return false;
        return HasLinks(Encoding.UTF8.GetString(buffer, 0, decoded));
    }

    private static Quota? ParseQuota(int source, string header)
    {
        long upload = 0, download = 0, total = 0, expire = 0;
        foreach (var field in header.Split(';'))
        {
            var parts = field.Split('=', 2, StringSplitOptions.TrimEntries);
            if (parts.Length != 2 || !decimal.TryParse(parts[1], NumberStyles.Float,
                    CultureInfo.InvariantCulture, out var number) || number < 0 || number > long.MaxValue) continue;
            var value = (long)number;
            switch (parts[0].ToLowerInvariant())
            {
                case "upload": upload = value; break;
                case "download": download = value; break;
                case "total": total = value; break;
                case "expire": expire = value; break;
            }
        }
        while (expire > 100_000_000_000L) expire /= 1000;
        if (total == 0 && upload == 0 && download == 0) return null;
        return new(source, upload, Math.Min(download, long.MaxValue - upload), total, expire);
    }
}
